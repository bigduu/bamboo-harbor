"""Exercise the runner without a provider or a real tunnel."""
from contextlib import contextmanager
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from email.message import Message
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).parent / "examples"))
import relay_bridge as bridge
import tb41


class Response:
    def __init__(self, status, offset, *parts):
        self.status = status
        self.parts = iter(parts)
        self.headers = Message()
        self.headers["Content-Type"] = "text/event-stream"
        self.headers["X-Stream-Offset"] = str(offset)
        self.getheader = self.headers.get

    def read1(self, _):
        block = next(self.parts, b"")
        if isinstance(block, Exception):
            raise block
        return block


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.stats = dict(reconnects=0, complete=0, recovered=0)
        self.headers = []

    @contextmanager
    def server(self, *responses):
        def request(method, path, body, headers):
            self.headers.append(dict(headers))
        with patch.object(bridge.time, "sleep"), patch.object(
                bridge.http.client, "HTTPSConnection") as connect:
            connect.return_value.request.side_effect = request
            connect.return_value.getresponse.side_effect = responses
            yield

    def run_client(self, write):
        bridge.forward(["https://first.invalid/v1", "https://second.invalid/v1"],
                       "task", b"{}", write, self.stats)

    def test_resume_after_cut(self):
        src = "data: 中文\n\ndata: [DONE]\n\n".encode()
        out = io.BytesIO()
        with self.server(Response(200, 0, src[:7], ConnectionResetError()),
                         Response(503, 0), Response(200, 7, src[7:-4], src[-4:])):
            self.run_client(out.write)
        self.assertEqual(src, out.getvalue())
        self.assertEqual(len(set(h["X-Stream-Id"] for h in self.headers)), 1)
        self.assertEqual([h["X-Stream-Offset"] for h in self.headers], ["0", "7", "7"])
        self.assertEqual(self.stats, dict(reconnects=2, complete=1, recovered=1))

    def test_no_replay_on_offset_mismatch_or_expiry(self):
        for status in (200, 410, 409, 403):
            with self.server(Response(status, 1)), self.assertRaises(bridge.RelayError):
                self.run_client(self.fail)

    def test_diagnostic_survives_valid_reward(self):
        key = AESGCM.generate_key(256)
        settings = dict(commit="abc", diagnostic_key=base64.b64encode(key))
        with tempfile.TemporaryDirectory() as path, patch("sys.stdout", new_callable=io.StringIO) as capture:
            f = Path(path, "tb41", "trial", "result.json")
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps(dict(reward_valid=True, verifier_result={"rewards":{"reward":0}},
                 exception_info={"exception_type":"NonZeroAgentExitCodeError", "exception_message":"sensitive"})))
            tb41.report(Path(path), "example", 0, settings, {"errors": 1})
            lines = capture.getvalue().splitlines()
        self.assertNotIn("sensitive", str(lines))
        encrypted = base64.b64decode(lines[0].split()[1])
        data = json.loads(AESGCM(key).decrypt(encrypted[:12], encrypted[12:], b"abc:example"))
        self.assertNotIn("collector_error", data["acp"])
        self.assertNotIn("sensitive", str(data))
        self.assertEqual(data["relay"]["errors"], 1)
        self.assertEqual(json.loads(lines[1].split(" ", 1)[1])["reward"], 0)


class DockerBridgeTest(unittest.TestCase):
    def test_task_network(self):
        import os
        import subprocess
        if not os.environ.get("CHECK_DOCKER_BRIDGE"):
            self.skipTest("Linux Docker network check")
        network = "check-relay-" + os.urandom(6).hex()
        subprocess.run(["docker", "network", "create", network], check=True)
        try:
            with patch.object(bridge, "verified_endpoint", return_value=["https://example.invalid"]), \
                    patch.object(bridge, "forward", side_effect=lambda e, t, b, w, m: w(b"data: [DONE]\n\n")), \
                    bridge.bridge({}, "test", {}) as url:
                subprocess.run(["docker", "run", "--rm", "--network", network, "python:3.12-slim",
                                "python", "-c", """
import sys, urllib.request
r = urllib.request.Request(sys.argv[1] + '/chat/completions', data=b'{}',
                           headers={'Authorization': 'Bearer test'})
with urllib.request.urlopen(r, timeout=10) as response:
    assert response.read() == b'data: [DONE]\\n\\n'
""", url], check=True, timeout=120)
        finally:
            subprocess.run(["docker", "network", "rm", network], check=True)


class LookupTests(unittest.TestCase):
    def test_fallback_preserves_tls_name_and_rejects_private_answers(self):
        import socket
        import relay_check
        from unittest.mock import Mock
        host = "test.trycloudflare.com"
        url = bridge.urlsplit("https://" + host + "/v1")
        conn = relay_check.relay_connection(url, 3)
        self.assertEqual(conn.host, host)
        self.assertTrue(conn._context.check_hostname)
        for answer, valid in [("127.0.0.1", False), ("10.0.0.1", False), ("1.1.1.1", True)]:
            reply = Mock(status=200)
            reply.read.return_value = json.dumps({"Status": 0, "Answer": [
                {"type": 1, "name": host + ".", "data": answer}]}).encode()
            with patch.object(socket, "create_connection", side_effect=[socket.gaierror(), "socket"]) as dial, \
                    patch.object(bridge.http.client, "HTTPSConnection") as tls:
                tls.return_value.getresponse.return_value = reply
                if valid:
                    self.assertEqual(conn._create_connection((host, 443)), "socket")
                    self.assertEqual(dial.call_args.args[0], (answer, 443))
                else:
                    with self.assertRaises(socket.gaierror):
                        conn._create_connection((host, 443))
                    self.assertEqual(dial.call_count, 1)

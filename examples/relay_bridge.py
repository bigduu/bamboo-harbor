"""Runner-side bridge for resumable OpenAI SSE, scoped to one Docker task."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import http.client
import ipaddress
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit

from relay_check import verified_endpoint


class RelayError(Exception):
    """A permanent rejection or an interrupted generation."""


def forward(endpoints, token, payload, write, metrics):
    """Retry transport only. Never start another generation on a broken stream."""
    ident = secrets.token_hex(16)
    offset = 0
    tail = b"\n"
    idle = time.monotonic() + 150
    failures = 0
    headers = {
        "Authorization": "Bearer " + token, "Content-Type": "application/json",
        "Accept-Encoding": "identity", "X-Stream-Id": ident,
    }
    while time.monotonic() < idle:
        url = urlsplit(endpoints[failures % len(endpoints)])
        conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=40)
        try:
            headers["X-Stream-Offset"] = str(offset)
            conn.request("POST", url.path.rstrip("/") + "/chat/completions", payload, headers)
            response = conn.getresponse()
            status = response.status
            if response.getheader("X-Stream-State") == "failed" or (
                    status < 500 and status not in (200, 408, 429)):
                raise RelayError("relay rejected stream")
            if status == 200:
                if (response.getheader("X-Stream-Offset") != str(offset)
                        or response.headers.get_content_type() != "text/event-stream"
                        or response.getheader("Content-Encoding") not in (None, "identity")):
                    raise RelayError("unexpected stream metadata")
                while True:
                    chunk = response.read1(65536)
                    if not chunk:
                        break
                    # Client-side write errors must not trigger upstream retries.
                    try:
                        write(chunk)
                    except OSError as exc:
                        raise RelayError("downstream disconnected") from exc
                    offset += len(chunk)
                    idle = time.monotonic() + 150
                    sample = tail + chunk
                    if any(end in sample.replace(b"\r\n", b"\n") for end in
                           (b"\ndata: [DONE]\n\n", b"\ndata:[DONE]\n\n")):
                        metrics["complete"] += 1
                        if failures:
                            metrics["recovered"] += 1
                        return
                    tail = sample[-64:]
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        failures += 1
        metrics["reconnects"] += 1
        time.sleep(min(failures, 5))
    raise RelayError("resume window exceeded")


@contextmanager
def bridge(settings, token, metrics):
    # Bind to docker0 only. No task receives the parent credential or the diagnostic key.
    address = subprocess.check_output([
        "docker", "network", "inspect", "bridge", "--format",
        "{{(index .IPAM.Config 0).Gateway}}",
    ], text=True).strip()
    ip = ipaddress.IPv4Address(address)
    if not ip.is_private or ip.is_unspecified or ip.is_loopback:
        raise ValueError("Expected a private Docker bridge")
    endpoints = verified_endpoint(settings)
    metrics.update(requests=0, complete=0, reconnects=0, recovered=0, errors=0)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.close_connection = True
            if self.path != "/v1/chat/completions" or not hmac.compare_digest(
                    self.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()):
                self.send_error(403)
                return
            size = self.headers.get("Content-Length", "")
            if not size.isdecimal() or len(size) > 9 or not 0 < int(size) <= 16 * 1024**2:
                self.send_error(413)
                return
            self.connection.settimeout(90)
            body = self.rfile.read(int(size))
            if len(body) != int(size):
                return
            metrics["requests"] += 1
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()

            def write(chunk):
                self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
            try:
                forward(endpoints, token, body, write, metrics)
                write(b"")
            except (RelayError, OSError):
                # Missing chunk terminator signals incomplete output to the client.
                metrics["errors"] += 1

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            metrics["errors"] += 1

    with Server((address, 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield "http://%s:%s/v1" % server.server_address
        finally:
            server.shutdown()
            thread.join()

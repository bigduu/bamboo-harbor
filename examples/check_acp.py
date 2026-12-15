"""Run a real ACP handshake with no model calls or external credentials."""

import json
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "harbor-agent.json").read_text())
env = {
    "PATH": str(root / ".venv/bin") + os.pathsep + os.environ["PATH"],
    "HOME": os.environ["HOME"],
    "ACP_RUNNER_REQUESTED_MODEL": "openai/smoke-model",
    "HOSTED_INFERENCE_TOKEN": "unused-smoke-test",
    "HOSTED_INFERENCE_URL": "http://127.0.0.1:1/v1",
}


if os.environ.get("CHECK_BUFFERED_SSE"):
    env["BAMBOO_HARBOR_BUFFERED_SSE"] = "1"
    env["BAMBOO_OPENAI_API_KEY"] = env.pop("HOSTED_INFERENCE_TOKEN")
    env["BAMBOO_OPENAI_BASE_URL"] = env.pop("HOSTED_INFERENCE_URL")


def request(proc, number, method, params):
    msg = dict(jsonrpc="2.0", id=number, method=method, params=params)
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    for line in proc.stdout:
        response = json.loads(line)
        if response.get("id") == number:
            if "error" in response:
                raise RuntimeError(response["error"])
            return response["result"]
    raise RuntimeError(f"ACP closed during {method} with code {proc.wait(timeout=5)}")


with tempfile.TemporaryDirectory() as workspace, subprocess.Popen(
    manifest["runtime"]["entrypoint"], cwd=root, env=env,
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
) as proc:
    try:
        hello = request(proc, 1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        assert hello["protocolVersion"] == 1
        session = request(proc, 2, "session/new", {"cwd": workspace, "mcpServers": []})
        assert session["sessionId"]
        options = request(proc, 3, "session/set_config_option", {
            "sessionId": session["sessionId"], "configId": "model", "value": "openai/smoke-model"
        })
        assert any(opt["id"] == "model" and opt["currentValue"] == "smoke-model"
                   for opt in options["configOptions"])
        print("Bamboo", manifest["version"], "ACP initialization, session and model checks passed")
    finally:
        proc.terminate()

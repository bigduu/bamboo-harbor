"""Install the pinned ACP source or explicitly run one fixed task."""

import argparse
import base64
import json
import hmac
import secrets
import http.client
import time
import os
import re
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit

parser = argparse.ArgumentParser()
parser.add_argument("--run", action="store_true", help="Run the verifier and enable inference")
args = parser.parse_args()
os.umask(0o077)
root = Path(__file__).resolve().parents[1]
hosted = json.loads((root / "examples/tb21.json").read_text())["config"]
source = hosted["agents"][0]["source"]
commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
constraints = root / "examples/constraints.in"
with tempfile.TemporaryDirectory() as folder:
    work = Path(folder)
    name = "bamboo-fix-git" if args.run else "bamboo-install"
    job = {
        "job_name": name, "jobs_dir": str(work), "install_only": True,
        "n_attempts": 1, "datasets": hosted["datasets"],
        "environment": {
            "type": "docker",
            "env": {"UV_CONSTRAINT": "/opt/harbor-acp-constraints.in"},
            "mounts": [{
                "type": "bind", "source": str(constraints), "read_only": True,
                "target": "/opt/harbor-acp-constraints.in", "bind": {"create_host_path": False},
            }],
        },
        "agents": [{
            "name": "acp", "kwargs": {"source": {
                "repo_url": f"https://github.com/{source['repo']}.git",
                "ref": commit, "source_dir": source["path"], "manifest_path": source["manifest"],
            }},
        }],
    }
    if args.run:
        if hosted["datasets"] != [{
            "name": "terminal-bench/terminal-bench-2-1", "ref": "6",
            "task_names": ["terminal-bench/fix-git"], "n_tasks": 1,
        }]:
            raise SystemExit("Unexpected dataset or task")
        settings = json.loads(base64.b64decode(os.environ.pop("BAMBOO_TRIAL"), validate=True))
        endpoint = urlsplit(settings["url"])
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username
                or endpoint.password or endpoint.query or endpoint.fragment
                or not settings["token"] or not settings["model"] or settings["commit"] != commit):
            raise SystemExit("Invalid endpoint, credential, model or source revision")
        if settings.get("check_relay"):
            # Authenticate the ephemeral relay before sending it a bearer token.
            for attempt in range(5):
                challenge = secrets.token_hex(24)
                expected = hmac.digest(settings["token"].encode(), challenge.encode(), "sha256").hex()
                conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=8)
                try:
                    conn.request("POST", endpoint.path.rstrip("/") + "/chat/completions",
                                 headers={"X-Relay-Check": challenge})
                    response = conn.getresponse()
                    proof = response.getheader("X-Relay-Proof", "")
                    if response.status == 401 and hmac.compare_digest(proof, expected):
                        print("Relay identity confirmed", flush=True)
                        break
                    print("Relay probe HTTP status", response.status, flush=True)
                except (OSError, http.client.HTTPException):
                    print("Relay probe connection failed", flush=True)
                finally:
                    conn.close()
                time.sleep(3)
            else:
                raise SystemExit("Relay unavailable, no inference attempted")
        job["install_only"] = False
        job.update(n_concurrent_trials=1, retry={"max_retries": 0})
        job["agents"][0].update(
            model_name=settings["model"],
            env={"BAMBOO_OPENAI_BASE_URL": settings["url"], "BAMBOO_OPENAI_API_KEY": settings["token"]},
        )
    config = work / "job.json"
    config.write_text(json.dumps(job))
    # Harbor logs and configs can contain agent environment variables.
    # Keep them off the public Actions log and discard them with the sandbox.
    print("Running one fix-git trial" if args.run else "Installing ACP source", flush=True)
    proc = subprocess.run(["harbor", "run", "-c", str(config)], cwd=work,
                          stdout=subprocess.DEVNULL if args.run else None, stderr=subprocess.STDOUT)
    if args.run:
        trials = list((work / name).glob("*/result.json"))
        if len(trials) != 1:
            raise SystemExit(f"No single trial result, Harbor exit code {proc.returncode}")
        trial = json.loads(trials[0].read_text())
        info = trial.get("exception_info") or {}
        error = info.get("exception_type", "")
        if error and re.fullmatch(r"[A-Za-z]{1,60}(?:Error|Exception)", error):
            print("Harbor exception", error)
        reward = ((trial.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        for phase in ("environment_setup", "agent_setup", "agent_execution", "verifier"):
            record = trial.get(phase) or {}
            print(phase, "finished" if record.get("finished_at") else "incomplete")
        usage = trial.get("agent_result") or {}
        for key in ("n_input_tokens", "n_output_tokens", "n_cache_tokens"):
            if type(usage.get(key)) is int:
                print(key, usage[key])
        if info or trial.get("reward_valid") is False or type(reward) not in (int, float) or reward not in (0, 1):
            raise SystemExit("No valid verifier score")
        print("Terminal-Bench 2.1 revision 6 / fix-git reward", reward)
    result = json.loads((work / name / "result.json").read_text())
    stats = result["stats"]
    if (proc.returncode or result["n_total_trials"] != 1 or stats["n_errored_trials"]
            or stats["n_completed_trials"] != 1 or stats["n_cancelled_trials"]):
        if args.run:
            raise SystemExit("Harbor trial failed")
        for error in (work / name).glob("*/exception.txt"):
            print(error.read_text()[-1800:])
        raise SystemExit("Harbor installation failed")
    print("Evaluated" if args.run else "Installed", source["repo"], commit)

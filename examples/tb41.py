"""One isolated task from the pinned Terminal-Bench 4.1.0 CPU selection."""

import base64
from contextlib import nullcontext
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from relay_check import verify
from relay_bridge import bridge
from acp_diagnostics import collect

DATASET = "4070d6cef56a7d20cb5dc98d5e10ada88a6b9440"


def config(task, work, commit, settings, cpus):
    spec = tomllib.loads((task / "task.toml").read_text())
    environment = spec["environment"]
    verifier = spec["verifier"]
    verify_env = verifier.get("environment", {})
    if (spec["task"]["name"] != "terminal-bench/" + task.name
            or environment.get("gpus") or verify_env.get("gpus")
            or verifier["environment_mode"] != "separate"):
        raise SystemExit("Unexpected task requirements")
    env = {
        "type": "docker",
        "env": {"UV_CONSTRAINT": "/opt/harbor-acp-constraints.in"},
        "mounts": [{
            "type": "bind", "source": str(HERE / "constraints.in"), "read_only": True,
            "target": "/opt/harbor-acp-constraints.in", "bind": {"create_host_path": False},
        }],
    }
    if max(environment["cpus"], verify_env.get("cpus", 0)) > cpus:
        # Docker rejects CPU limits larger than the runner's core count.
        env["cpu_enforcement_policy"] = "ignore"
        print("CPU constrained by runner", cpus, flush=True)
    token = hmac.digest(settings["token"].encode(), b"task:" + task.name.encode(), "sha256").hex()
    agent = ({"import_path": "skills_acp:BambooSkillsAgent"}
             if environment.get("skills_dir") else {"name": "acp"})
    return {
        "job_name": "tb41", "jobs_dir": str(work), "n_attempts": 1,
        "n_concurrent_trials": 1, "retry": {"max_retries": 0},
        "tasks": [{"path": str(task)}], "environment": env,
        "verifier": {"import_path": "docker_verifier:SeparateVerifier"},
        "agents": [{
            **agent, "model_name": settings["model"],
            "env": {"BAMBOO_OPENAI_BASE_URL": settings["url"], "BAMBOO_OPENAI_API_KEY": token,
                    **({"BAMBOO_HARBOR_BUFFERED_SSE": "1"} if settings.get("buffered_sse") else {})},
            "kwargs": {"source": {
                "repo_url": "https://github.com/bigduu/bamboo-harbor.git",
                "ref": commit, "source_dir": ".", "manifest_path": "harbor-agent.json",
            }},
        }],
    }


def save_diagnostics(work, trial, name, settings, metrics):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = base64.b64decode(settings["diagnostic_key"], validate=True)
    nonce = os.urandom(12)
    try:
        details = collect(work, trial)
    except Exception:
        details = {"collector_error": True}
    payload = json.dumps({"task": name, "relay": metrics, "acp": details}).encode()
    context = (settings["commit"] + ":" + name).encode()
    ciphertext = AESGCM(key).encrypt(nonce, payload, context)
    print("TB41_DIAGNOSTIC", base64.b64encode(nonce + ciphertext).decode(), flush=True)


def report(work, name, code, settings, metrics):
    trials = list((work / "tb41").glob("*/result.json"))
    trial = json.loads(trials[0].read_text()) if len(trials) == 1 else {}
    if settings.get("diagnostic_key"):
        save_diagnostics(work, trial, name, settings, metrics)
    info = trial.get("exception_info") or {}
    error = info.get("exception_type", "")
    if not re.fullmatch(r"[A-Za-z0-9_.]{0,80}", error):
        error = "UnknownError"
    reward = ((trial.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    valid = trial.get("reward_valid") is True and type(reward) in (int, float) and 0 <= reward <= 1
    phases = ["environment_setup", "agent_setup", "agent_execution", "verifier"]
    usage = trial.get("agent_result") or {}
    summary = {
        "task": name, "reward": reward if valid else None, "error": error or None,
        "code": code, "started": [p for p in phases if (trial.get(p) or {}).get("started_at")],
    }
    acp = (usage.get("metadata") or {}).get("acp") or {}
    resolved = acp.get("resolved_session_model_id")
    summary.update(
        acp_error=bool(acp.get("error")),
        model_error=bool(acp.get("set_model_error")),
        model_matched=resolved == acp.get("requested_model") if resolved else None,
        prompt_response=acp.get("prompt_response") is not None,
    )
    for key in ("n_input_tokens", "n_output_tokens", "n_cache_tokens"):
        if type(usage.get(key)) is int:
            summary[key] = usage[key]
    if not valid:
        # Only report fixed diagnostic categories from private logs.
        text = (work / "output").read_text(errors="ignore")[-30000:] + str(info)
        for path in (work / "tb41").glob("*/verifier/test-stdout.txt"):
            text += path.read_text(errors="ignore")[-5000:]
        for log in (work / "tb41").glob("*/trial.log"):
            text += log.read_text(errors="ignore")[-20000:]
        categories = (
            "no space left", "out of memory", "permission denied", "rate limit",
            "timed out", "untrusted parent", "failed to solve", "too many requests",
            "invalid value", "validation error", "cannot connect", "unhealthy",
            "failed to start", "dependency failed", "didn't complete successfully",
            "manifest unknown", "no matching manifest", "failed to fetch", "pull access denied",
            "not found", "failed to resolve", "network is unreachable", "exit code",
            "connection refused", "connection reset", "failed to build", "lockfile",
            "checksum", "invalid mount", "unsupported", "exited", "timeout",
            "no such file", "access denied", "syntax error", "read-only file system",
            "failed to create", "unavailable", "unauthorized", "failed to bind",
            "resource temporarily unavailable", "failed to copy", "not running",
        )
        summary["diagnostic"] = ", ".join(reason for reason in categories if reason in text.lower())
    print("TB41_RESULT", json.dumps(summary), flush=True)
    if not valid:
        raise SystemExit("Unscored trial")


def main():
    os.umask(0o077)
    name = os.environ["TASK"]
    if name not in json.loads((HERE / "tb41-tasks.json").read_text()):
        raise SystemExit("Unexpected task")
    dataset = HERE.parent / "benchmark"
    task = dataset / "tasks" / name
    def head(directory):
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=directory, text=True).strip()
    commit = head(HERE.parent)
    settings = json.loads(base64.b64decode(os.environ.pop("BAMBOO_TB41"), validate=True))
    if head(dataset) != DATASET or commit != settings["commit"] or name not in settings["tasks"]:
        raise SystemExit("Unexpected source or task")
    metrics = {}
    if settings.get("resume_sse"):
        token = hmac.digest(settings["token"].encode(), b"task:" + name.encode(), "sha256").hex()
        endpoint = bridge(settings, token, metrics)
    else:
        verify(settings)
        endpoint = nullcontext(settings["url"])
    cpus = int(subprocess.check_output(["docker", "info", "--format", "{{.NCPU}}"]))
    print("Runner cores", cpus, "free disk GiB", shutil.disk_usage("/").free // 2**30, flush=True)
    with tempfile.TemporaryDirectory() as tmp, endpoint as url:
        work = Path(tmp)
        cfg = work / "job.json"
        cfg.write_text(json.dumps(config(task, work, commit, dict(settings, url=url), cpus)))
        env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG") if k in os.environ}
        env.update(PYTHONPATH=str(HERE), LITELLM_LOCAL_MODEL_COST_MAP="True")
        with (work / "output").open("wb") as log:
            run = subprocess.run(["harbor", "run", "-c", str(cfg)], cwd=work, env=env,
                                 stdout=log, stderr=subprocess.STDOUT, umask=0o022)
        report(work, name, run.returncode, settings, metrics)


if __name__ == "__main__":
    main()

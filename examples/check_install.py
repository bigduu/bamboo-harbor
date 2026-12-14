"""Install the pinned GitHub source on one disposable Harbor Docker sandbox."""

import json
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
hosted = json.loads((root / "examples/tb21.json").read_text())["config"]
source = hosted["agents"][0]["source"]
commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
constraints = root / "examples/constraints.in"
with tempfile.TemporaryDirectory() as folder:
    work = Path(folder)
    name = "bamboo-install"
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
    config = work / "install.json"
    config.write_text(json.dumps(job))
    proc = subprocess.run(["harbor", "run", "-c", str(config)], cwd=work)
    result = json.loads((work / name / "result.json").read_text())
    stats = result["stats"]
    if (proc.returncode or result["n_total_trials"] != 1 or stats["n_errored_trials"]
            or stats["n_completed_trials"] != 1 or stats["n_cancelled_trials"]):
        for error in (work / name).glob("*/exception.txt"):
            print(error.read_text()[-1800:])
        raise SystemExit("Harbor installation failed")
    print("Installed", source["repo"], commit, "without running inference or verification")

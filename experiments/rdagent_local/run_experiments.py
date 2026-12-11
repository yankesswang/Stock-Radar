"""Run bounded RD-Agent cases in the dedicated Linux CPU sandbox.

Requires the prebuilt image, task-specific Colima context, and loopback model
tunnel. It never changes the user's default Docker context or application env.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", nargs="+", choices=["preflight", "baseline", "factor", "model"], default=["preflight", "baseline", "factor", "model"])
    parser.add_argument("--image", default="stock-radar-rd-cpu:3")
    parser.add_argument("--context", default="colima-stock-radar-rd")
    parser.add_argument("--attempt", default="1")
    args = parser.parse_args()
    if not args.attempt.isdigit():
        parser.error("Attempt identifier must be numeric")
    runtime = ROOT / "data/research/rdagent-runtime"
    command = ["docker", "--context", args.context]
    actual_hashes = subprocess.check_output(command + ["run", "--rm", "--entrypoint", "sha256sum", args.image,
                                                       "/opt/experiment/local_backend.py", "/opt/experiment/run_workflow.py",
                                                       "/opt/experiment/sitecustomize.py"], text=True)
    for line in actual_hashes.splitlines():
        value, path = line.split()
        expected = hashlib.sha256((SOURCE / Path(path).name).read_bytes()).hexdigest()
        if value != expected:
            raise RuntimeError(f"Image source mismatch for {path}; rebuild before executing")
    identity = subprocess.check_output(command + ["image", "inspect", args.image, "--format", "{{.Id}}"], text=True).strip()
    results = {}
    for mode in args.modes:
        case = runtime / "results" / f"{mode}-attempt{args.attempt}"
        case.mkdir(parents=True, exist_ok=False)
        container = f"stock-radar-rd-{mode}-{args.attempt}"
        settings = {"mode": mode, "image_id": identity, "context": args.context,
                    "started_at": datetime.now(timezone.utc).isoformat(), "timeout_seconds": 1800,
                    "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in SOURCE.glob("*.py")}}
        (case / "host_manifest.json").write_text(json.dumps(settings, indent=2) + "\n")
        invocation = command + ["run", "--rm", "--name", container, "--network", "host",
                                "--cpus", "2", "--memory", "1800m", "--memory-swap", "2500m",
                                "--pids-limit", "256", "--shm-size", "256m", "--cap-drop", "ALL",
                                "--security-opt", "no-new-privileges",
                                "--mount", f"type=bind,source={runtime / 'input'},target=/input,readonly",
                                "--mount", f"type=bind,source={case},target=/run",
                                args.image, "--mode", mode]
        print(f"Running {mode} with {identity}", flush=True)
        with (case / "console.log").open("w") as log:
            try:
                process = subprocess.run(invocation, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
                returncode = process.returncode
            except subprocess.TimeoutExpired:
                subprocess.run(command + ["rm", "-f", container], capture_output=True)
                returncode = 124
        settings.update(finished_at=datetime.now(timezone.utc).isoformat(), returncode=returncode)
        status = case / "status.json"
        results[mode] = json.loads(status.read_text()) if status.exists() else {"status": "failed_without_status", "returncode": returncode}
        settings["status"] = results[mode]["status"]
        (case / "host_manifest.json").write_text(json.dumps(settings, indent=2) + "\n")
        print(f"Finished {mode}: {settings['status']}, exit {returncode}", flush=True)
        if mode == "preflight" and (returncode != 0 or results[mode]["status"] != "preflight_passed"):
            raise RuntimeError(f"Preflight failed; inspect {case / 'console.log'} before evolution")
        if mode == "baseline" and (returncode != 0 or results[mode]["status"] != "baseline_passed"):
            raise RuntimeError(f"Baseline failed; inspect {case / 'console.log'} before evolution")
    (runtime / f"attempt{args.attempt}.json").write_text(json.dumps(results, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()

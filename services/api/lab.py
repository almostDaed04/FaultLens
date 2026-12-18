"""Trusted checkout fixtures, pinned Git snapshots and bounded test execution."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

DEMO = Path(__file__).resolve().parents[1] / "demo"
FILES = ("order.py", "payment.py", "user.py", "exercise.py")
IMAGE = "python:3.12-slim"


@dataclass(frozen=True)
class Fault:
    title: str
    signature: str
    status: int
    file: str
    original: str
    regression: str
    cause: str


FAULTS = {
    "retry": Fault(
        "Checkout retry creates two charges", "duplicate_charge", 409,
        "payment.py", 'key = data["key"]', 'key = data["key"] + str(len(ledger))',
        "Payment appends the ledger size to the checkout key, so each retry gets a different key. "
        "Restoring the ledger lookup makes retries return the first charge.",
    ),
    "timeout": Fault(
        "Checkout times out waiting for payment", "payment_timeout", 504,
        "order.py", 'post("payment", data, timeout=1.0)', 'post("payment", data, timeout=0.02)',
        "Order gives Payment 20 ms for a 120 ms operation. Restoring the one-second "
        "client timeout lets the checkout complete within the fixture budget.",
    ),
    "schema": Fault(
        "Order rejects the payment response", "invalid_payment_response", 500,
        "payment.py", 'return 200, {"charge_id": charge_id}', 'return 200, {"payment_id": charge_id}',
        "Payment returns payment_id while Order reads charge_id. Restoring the contract "
        "prevents a successful charge from becoming an HTTP 500.",
    ),
}


def digest(value):
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()


def git(path, *args, patch=None):
    env = {
        "PATH": os.environ["PATH"], "HOME": str(path),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
        "GIT_AUTHOR_NAME": "FaultLens Lab", "GIT_COMMITTER_NAME": "FaultLens Lab",
        "GIT_AUTHOR_EMAIL": "lab@faultlens.invalid", "GIT_COMMITTER_EMAIL": "lab@faultlens.invalid",
    }
    return subprocess.run(["git", *args], input=patch, text=True, cwd=path, env=env,
                          capture_output=True, check=True, timeout=8).stdout


def deploy(path, case):
    """Create a reproducible two-commit mini repository, separate from the user's checkout."""
    for name in FILES:
        (path / name).write_bytes((DEMO / name).read_bytes().replace(b"\r\n", b"\n"))
    git(path, "init", "-q")
    git(path, "add", *FILES)
    git(path, "commit", "-qm", "Healthy checkout")
    fault = FAULTS[case]
    target = path / fault.file
    content = target.read_text()
    if content.count(fault.original) != 1:
        raise ValueError("Fixture source changed")
    target.write_text(content.replace(fault.original, fault.regression), newline="\n")
    git(path, "commit", "-qam", "Deploy checkout change")
    return git(path, "rev-parse", "HEAD").strip()


class Runner:
    def __init__(self, mode):
        if mode not in ("local", "docker"):
            raise ValueError("FAULTLENS_RUNNER must be local or docker")
        self.mode = mode
        if mode == "docker":
            self.identity = subprocess.run(
                ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"],
                timeout=10, capture_output=True, check=True, text=True,
            ).stdout.strip()
        else:
            self.identity = "local-python:" + sys.version.split()[0]

    def execute(self, source, case):
        if case not in (*FAULTS, "suite"):
            raise ValueError("Unknown fixture")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in FILES:
                shutil.copyfile(source / name, root / name)
            cmd = [sys.executable, "-I", "-B", "exercise.py", case]
            container = "faultlens-" + uuid.uuid4().hex
            env = {"PATH": os.environ["PATH"]}
            if self.mode == "docker":
                root.chmod(0o755)
                for name in FILES:
                    (root / name).chmod(0o444)
                cmd = ["docker", "run", "--rm", "--name", container, "--network=none",
                       "--memory=128m", "--cpus=1", "--pids-limit=48", "--read-only",
                       "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
                       "-v", f"{root}:/fixture:ro", "-w", "/fixture", self.identity,
                       "python", "-I", "-B", "exercise.py", case]
                env = None
            started = time.monotonic()
            try:
                proc = subprocess.run(cmd, cwd=root, timeout=10, capture_output=True,
                                      text=True, env=env)
            except subprocess.TimeoutExpired:
                if self.mode == "docker":
                    subprocess.run(["docker", "rm", "-f", container], timeout=5, capture_output=True)
                raise
            duration = round(1000 * (time.monotonic() - started))
            if proc.returncode not in (0, 1) or not proc.stdout:
                raise RuntimeError("Checkout runner did not return a test result")
            results = json.loads(proc.stdout)
            expected = ["normal", "retry", "timeout", "schema", "denied"] if case == "suite" else [case]
            if [r["case"] for r in results] != expected:
                raise RuntimeError("Incomplete checkout test results")
            output = " · ".join(
                f"{r['case']} HTTP {r['http_status']} / {r['charges_created']} created / "
                + (r["response"].get("error") or "OK") for r in results
            )
            gate = dict(command_id=f"checkout-{case}", exit_code=proc.returncode,
                        passed=proc.returncode == 0 and all(row["passed"] for row in results),
                        duration_ms=duration, output=output, output_digest=digest(proc.stdout))
            if case in FAULTS:
                row = results[0]
                fault = FAULTS[case]
                gate["matched_expected_failure"] = (
                    proc.returncode == 1 and not row["passed"] and row["http_status"] == fault.status
                    and row["response"].get("error") == fault.signature
                )
            return gate, results[0]


def trigger(case, runner):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        revision = deploy(root, case)
        gate, observation = runner.execute(root, case)
        if not gate["matched_expected_failure"]:
            raise RuntimeError("Checkout did not produce the expected incident")
        return revision, observation

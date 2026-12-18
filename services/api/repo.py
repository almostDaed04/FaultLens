"""Pinned Git repository inspection and GitHub webhook normalization."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .security import redact_secrets, validate_repo_path, validate_unified_diff

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _run_git(repo_path: Path, *args: str, input_text: str | None = None, timeout: int = 10) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_path,
        input=input_text,
        text=True,
        env=env,
        capture_output=True,
        check=True,
        timeout=timeout,
    )
    return proc.stdout


class RepoInspector:
    """Read-only inspector over an allowlisted local Git repository at a pinned SHA."""

    def __init__(self, local_path: str | Path, allowed_paths: list[str] | None = None) -> None:
        self.path = Path(local_path).resolve()
        self.allowed_paths = [validate_repo_path(p) for p in (allowed_paths or [])]
        if not self.path.is_dir() or not (self.path / ".git").exists():
            raise ValueError("Registered path is not a valid Git repository")

    def verify_revision(self, sha: str) -> None:
        if not _SHA_RE.match(sha):
            raise ValueError("Revision must be a 40-character hex commit SHA")
        _run_git(self.path, "cat-file", "-e", f"{sha}^{{commit}}")

    def commit_diff(self, sha: str, max_bytes: int = 32 * 1024) -> str:
        self.verify_revision(sha)
        try:
            diff = _run_git(self.path, "diff", "--no-color", f"{sha}^", sha)
        except subprocess.CalledProcessError:
            diff = _run_git(self.path, "show", "--no-color", "--format=", sha)
        raw = redact_secrets(diff)
        if len(raw.encode("utf-8")) > max_bytes:
            return raw[:max_bytes] + "\n... [diff truncated]\n"
        return raw

    def read_file_at(self, sha: str, rel_path: str, max_lines: int = 200) -> str:
        self.verify_revision(sha)
        clean = validate_repo_path(rel_path)
        if self.allowed_paths and clean not in self.allowed_paths:
            raise ValueError(f"Path '{clean}' is outside repository allowlist")
        content = _run_git(self.path, "show", f"{sha}:{clean}")
        lines = redact_secrets(content).splitlines()[:max_lines]
        return "\n".join(f"{idx + 1}: {line}" for idx, line in enumerate(lines))

    def changed_files(self, sha: str) -> list[str]:
        self.verify_revision(sha)
        try:
            out = _run_git(self.path, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        except subprocess.CalledProcessError:
            return []
        files: list[str] = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                clean = validate_repo_path(line)
            except ValueError:
                continue
            if not self.allowed_paths or clean in self.allowed_paths:
                files.append(clean)
        return files

    def check_patch_applies(self, unified_diff: str, max_bytes: int = 64 * 1024) -> list[str]:
        paths = validate_unified_diff(
            unified_diff,
            allowed_paths=self.allowed_paths or None,
            max_bytes=max_bytes,
        )
        _run_git(self.path, "apply", "--check", "-", input_text=unified_diff)
        return paths


def parse_github_webhook(event_type: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize failing GitHub webhook events into FaultLens alert incident payloads."""
    repo = payload.get("repository") or {}
    owner = (repo.get("owner") or {}).get("login") or (repo.get("owner") or {}).get("name") or ""
    name = repo.get("name") or ""
    if not owner or not name:
        return None

    if event_type == "workflow_run":
        run = payload.get("workflow_run") or {}
        if payload.get("action") != "completed" or run.get("conclusion") not in {
            "failure",
            "timed_out",
        }:
            return None
        sha = run.get("head_sha") or ""
        if not _SHA_RE.match(sha):
            return None
        wf_name = run.get("name") or "CI workflow"
        return {
            "service": name,
            "severity": "high",
            "environment": "ci",
            "summary": f"Workflow failed: {wf_name}",
            "description": (
                f"GitHub Actions workflow '{wf_name}' finished with conclusion "
                f"'{run.get('conclusion')}' on commit {sha[:12]}."
            ),
            "trace_id": f"gh-run-{run.get('id', sha[:12])}",
            "fingerprint": f"github:{owner}/{name}:workflow:{wf_name}:{sha[:12]}",
            "repository": {"owner": owner, "name": name, "commit_sha": sha},
        }

    if event_type == "deployment_status":
        ds = payload.get("deployment_status") or {}
        dep = payload.get("deployment") or {}
        if ds.get("state") not in {"failure", "error"}:
            return None
        sha = dep.get("sha") or ""
        if not _SHA_RE.match(sha):
            return None
        env = ds.get("environment") or dep.get("environment") or "production"
        desc = ds.get("description") or f"Deployment entered state '{ds.get('state')}'."
        return {
            "service": name,
            "severity": "critical" if env == "production" else "high",
            "environment": env,
            "summary": f"Deployment {ds.get('state')} in {env}",
            "description": redact_secrets(str(desc)),
            "trace_id": f"gh-deploy-{dep.get('id', sha[:12])}",
            "fingerprint": f"github:{owner}/{name}:deploy:{env}:{sha[:12]}",
            "repository": {"owner": owner, "name": name, "commit_sha": sha},
        }

    return None


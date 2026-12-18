"""Bounded LangGraph investigation workflow for both checkout lab and external incidents."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from .lab import FAULTS, deploy, digest, git
from .llm import propose_change, propose_external_patch, propose_hypotheses
from .repo import RepoInspector
from .security import redact_obj, redact_secrets

STEPS = {
    "monitor": "Detect failure signature",
    "collect": "Correlate logs and trace",
    "hypothesize": "Rank evidence-backed hypotheses",
    "inspect": "Inspect the deployment diff",
    "reproduce": "Reproduce the original failure",
    "propose": "Generate a candidate patch",
    "verify": "Run patched checks and regressions",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_run(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "incident_id": item["id"],
        "status": "investigating",
        "repository_revision": item["repository"]["commit_sha"],
        "workflow_version": "faultlens-v2",
        "current_step": "monitor",
        "updated_at": now(),
        "steps": [
            {"id": key, "name": name, "status": "pending", "detail": "Queued"}
            for key, name in STEPS.items()
        ],
    }


def pending_gate(case: str) -> dict[str, Any]:
    return {
        "command_id": "checkout-" + case,
        "exit_code": None,
        "passed": False,
        "output": "Not executed",
    }


def passed(report: dict[str, Any]) -> bool:
    v = report.get("verification")
    if not v or not report.get("patch"):
        return False
    baseline = v["baseline"]
    return (
        baseline["exit_code"] == 1
        and baseline.get("matched_expected_failure") is True
        and v["patched"]["command_id"] == baseline["command_id"]
        and all(
            v[k]["exit_code"] == 0 and v[k]["passed"] is True
            for k in ("patched", "regressions")
        )
        and digest(report["patch"]["unified_diff"]) == report["patch"]["diff_digest"]
    )


def investigate(
    item: dict[str, Any],
    case: str,
    observed: dict[str, Any],
    run: dict[str, Any],
    runner: Any,
    save: Callable[[dict[str, Any], dict[str, Any] | None], None],
    *,
    telemetry: Any | None = None,
    repo_record: dict[str, Any] | None = None,
    max_patch_bytes: int = 64 * 1024,
) -> None:
    """Persist progress at each LangGraph node boundary.

    Supports:
    - Trusted checkout lab fixtures (`retry`, `timeout`, `schema`) with full reproduction & verification.
    - External incidents (`external`) with telemetry correlation, registered Git inspection,
      hypothesis ranking, and optional LLM patch proposal (always honest `needs_review` if unverified).
    """
    if case in FAULTS:
        _investigate_lab(item, case, observed, run, runner, save)
    else:
        _investigate_external(
            item,
            observed,
            run,
            save,
            telemetry=telemetry,
            repo_record=repo_record,
            max_patch_bytes=max_patch_bytes,
        )


def _investigate_lab(
    item: dict[str, Any],
    case: str,
    observed: dict[str, Any],
    run: dict[str, Any],
    runner: Any,
    save: Callable[[dict[str, Any], dict[str, Any] | None], None],
) -> None:
    trace = item["trace_id"]
    revision = run["repository_revision"]
    fault = FAULTS[case]
    observed_clean = redact_obj(observed)
    report: dict[str, Any] = {
        "run_id": run["id"],
        "verdict": "needs_review",
        "evidence": [],
        "hypotheses": [],
        "spans": observed_clean.get("spans", []),
        "root_cause": {
            "claim": "Investigation incomplete",
            "status": "unconfirmed",
            "evidence_ids": [],
        },
        "patch": None,
        "verification": None,
        "review": {"decision": "pending"},
        "limitations": [f"Checkout lab only · {runner.identity} · no production changes."],
    }
    if runner.mode == "local":
        report["limitations"].append(
            "Tests ran in disposable local processes without Docker isolation."
        )

    def evidence(
        kind: str,
        service: str,
        locator: str,
        content: str,
        at: str | None = None,
        why_relevant: str = "",
    ) -> str:
        eid = f"ev-{len(report['evidence']) + 1}"
        sanitized = redact_secrets(content)
        report["evidence"].append(
            {
                "id": eid,
                "kind": kind,
                "service": service,
                "observed_at": at or now(),
                "locator": locator,
                "excerpt": sanitized,
                "digest": digest(sanitized),
                "trace_id": trace,
                "why_relevant": why_relevant,
            }
        )
        report["root_cause"]["evidence_ids"].append(eid)
        return eid

    def monitor(state: dict[str, Any]) -> dict[str, Any]:
        if (
            observed_clean["trace_id"] != trace
            or observed_clean["response"].get("error") != fault.signature
            or observed_clean["http_status"] != fault.status
        ):
            raise ValueError("Incident does not match the checkout")
        return {"summary": f"HTTP {fault.status} · {fault.signature} · trace {trace[:12]}"}

    def collect(state: dict[str, Any]) -> dict[str, Any]:
        services: set[str] = set()
        for n, row in enumerate(observed_clean["logs"]):
            if row["trace_id"] == trace:
                services.add(row["service"])
                evidence(
                    "log",
                    row["service"],
                    f"trace:{trace}/log/{n}",
                    json.dumps(row, sort_keys=True),
                    row["at"],
                    why_relevant=f"Captured {row['service']} log event '{row.get('event', '')}'",
                )
        if services != {"order", "user", "payment"} or not all(
            span["trace_id"] == trace for span in observed_clean["spans"]
        ):
            raise ValueError("Incomplete trace")
        evidence(
            "trace",
            "order",
            f"trace:{trace}",
            json.dumps(observed_clean["spans"], indent=2),
            item["observed_at"],
            why_relevant="Correlated distributed trace spans across order, user, and payment",
        )
        return {
            "summary": (
                f"{len(observed_clean['logs'])} logs and "
                f"{len(observed_clean['spans'])} spans across 3 services"
            )
        }

    def hypothesize(state: dict[str, Any]) -> dict[str, Any]:
        hyps, source = propose_hypotheses(
            summary=f"{fault.title} ({fault.signature}, HTTP {fault.status})",
            evidence_items=report["evidence"],
            fallback_claim=fault.cause,
        )
        report["hypotheses"] = hyps
        return {
            "summary": f"{len(hyps)} ranked hypothesis generated ({source})",
        }

    def inspect(state: dict[str, Any]) -> dict[str, Any]:
        # On a bounded retry from reproduce, reuse the clean pinned repo instead of stacking commits.
        if (root / ".git").exists():
            git(root, "reset", "--hard", revision)
            current_sha = git(root, "rev-parse", "HEAD").strip()
        else:
            current_sha = deploy(root, case)
        if current_sha != revision:
            raise ValueError("Fixture revision changed")
        change = git(root, "diff", "HEAD^", "HEAD", "--", fault.file)
        if fault.regression not in change:
            raise ValueError("Deployed change missing")
        evidence(
            "code",
            fault.file[:-3],
            f"git:{revision}/{fault.file}",
            change,
            why_relevant=f"Deployment commit {revision[:8]} modified {fault.file}",
        )
        return {**state, "change": change, "summary": f"Deployment {revision[:8]} changed {fault.file}"}

    def reproduce(state: dict[str, Any]) -> dict[str, Any]:
        attempts_remaining = int(state.get("attempts_remaining", 0))
        gate, _ = runner.execute(root, case)
        report["verification"] = {
            "fixture_id": case,
            "image_digest": runner.identity,
            "baseline": gate,
            "patched": pending_gate(case),
            "regressions": pending_gate("suite"),
        }
        evidence(
            "test",
            "order",
            f"run:{run['id']}/baseline",
            gate["output"],
            why_relevant="Baseline reproduction output on pinned failing revision",
        )
        if not gate["matched_expected_failure"]:
            if attempts_remaining > 0:
                return {
                    **state,
                    "attempts_remaining": attempts_remaining - 1,
                    "retry_inspect": True,
                    "summary": f"Baseline mismatch; retrying inspection ({attempts_remaining} attempt left)",
                }
            raise ValueError("Expected baseline failure was not reproduced")
        for h in report["hypotheses"]:
            if h["rank"] == 1:
                h["status"] = "reproduced"
        return {**state, "retry_inspect": False, "summary": gate["output"]}

    def propose(state: dict[str, Any]) -> dict[str, Any]:
        replacement, explanation, source = propose_change(fault, state["change"], observed_clean)
        target = root / fault.file
        target.write_text(
            target.read_text().replace(fault.regression, replacement, 1),
            newline="\n",
        )
        diff = git(root, "diff", "--", fault.file)
        if not diff or diff != git(root, "diff", "HEAD", "HEAD^", "--", fault.file):
            raise ValueError("Diff outside the single allowed repair")
        git(root, "restore", "--", fault.file)
        report["patch"] = {
            "id": str(uuid.uuid4()),
            "base_sha": revision,
            "changed_paths": [fault.file],
            "unified_diff": diff,
            "diff_digest": digest(diff),
            "source": source,
        }
        report["root_cause"].update(claim=explanation, status="reproduced")
        report["limitations"].append(source + ". Edits are restricted to the known regression.")
        return {"summary": f"{source} · {fault.file}"}

    def verify(state: dict[str, Any]) -> dict[str, Any]:
        git(root, "apply", "--check", "-", patch=report["patch"]["unified_diff"])
        git(root, "apply", "-", patch=report["patch"]["unified_diff"])
        if git(root, "diff", "--exit-code", "HEAD^", "--"):
            raise ValueError("Applied tree differs from the expected repair")
        v = report["verification"]
        for name, test in (("patched", case), ("regressions", "suite")):
            gate, _ = runner.execute(root, test)
            v[name] = gate
            evidence(
                "test",
                "order",
                f"run:{run['id']}/{name}",
                gate["output"],
                why_relevant=f"Verification gate '{name}' on patched tree",
            )
        if not passed(report):
            raise ValueError("Verification gates failed")
        report["verdict"] = "verified_for_fixture"
        report["root_cause"]["status"] = "verified_for_fixture"
        for h in report["hypotheses"]:
            if h["rank"] == 1:
                h["status"] = "verified_for_fixture"
        return {"summary": "Original checkout passed and all five regression checks passed."}

    def node(step: dict[str, Any], fn: Callable[[dict[str, Any]], dict[str, Any]]):
        def execute(state: dict[str, Any]) -> dict[str, Any]:
            run["current_step"] = step["id"]
            run["status"] = {"reproduce": "reproducing", "verify": "verifying"}.get(
                step["id"], "investigating"
            )
            step.update(status="running", at=now(), detail="In progress")
            save(run, None)
            result = fn(state)
            step.update(status="complete", at=now(), detail=result["summary"])
            save(run, None)
            return {**state, **result}

        return execute

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        graph = StateGraph(dict)
        step_map = {step["id"]: step for step in run["steps"]}
        for step_id, fn in (
            ("monitor", monitor),
            ("collect", collect),
            ("hypothesize", hypothesize),
            ("inspect", inspect),
            ("reproduce", reproduce),
            ("propose", propose),
            ("verify", verify),
        ):
            graph.add_node(step_id, node(step_map[step_id], fn))
        graph.add_edge(START, "monitor")
        graph.add_edge("monitor", "collect")
        graph.add_edge("collect", "hypothesize")
        graph.add_edge("hypothesize", "inspect")
        graph.add_edge("inspect", "reproduce")
        # Bounded retry edge from reproduce back to inspect (max 1 retry per docs/ARCHITECTURE.md).
        graph.add_conditional_edges(
            "reproduce",
            lambda state: "inspect" if state.get("retry_inspect") else "propose",
            {"inspect": "inspect", "propose": "propose"},
        )
        graph.add_edge("propose", "verify")
        graph.add_edge("verify", END)
        try:
            graph.compile().invoke({"attempts_remaining": 1})
            run.update(status="awaiting_review", current_step="review", error_class=None, retryable=False)
        except Exception as exc:
            logging.exception("Investigation %s failed", run["id"])
            reason = (
                f"Stopped during {run['current_step']} ({type(exc).__name__}). Check the API logs."
            )
            for step in run["steps"]:
                if step["status"] == "running":
                    step.update(status="failed", detail=reason, at=now())
            report["verdict"] = "needs_review"
            report["limitations"].append(reason)
            run.update(
                status="needs_review",
                error_class=type(exc).__name__,
                retryable=isinstance(exc, TimeoutError),
            )
        save(run, report)


def _investigate_external(
    item: dict[str, Any],
    observed: dict[str, Any],
    run: dict[str, Any],
    save: Callable[[dict[str, Any], dict[str, Any] | None], None],
    *,
    telemetry: Any | None = None,
    repo_record: dict[str, Any] | None = None,
    max_patch_bytes: int = 64 * 1024,
) -> None:
    """Evidence-first investigation over external alerts, OTLP/Loki/Jaeger telemetry, and Git repos."""
    trace = item["trace_id"]
    tenant_id = item.get("_tenant_id", "default")
    revision = run["repository_revision"]
    observed_clean = redact_obj(observed or {})
    report: dict[str, Any] = {
        "run_id": run["id"],
        "verdict": "needs_review",
        "evidence": [],
        "hypotheses": [],
        "spans": [],
        "root_cause": {
            "claim": "External incident triaged; automated reproduction sandbox not attached.",
            "status": "unconfirmed",
            "evidence_ids": [],
        },
        "patch": None,
        "verification": None,
        "review": {"decision": "pending"},
        "limitations": [
            "External incident: no automated fixture runner is attached, so verdict stays needs_review."
        ],
    }

    def evidence(
        kind: str,
        service: str,
        locator: str,
        content: str,
        at: str | None = None,
        why_relevant: str = "",
    ) -> str:
        eid = f"ev-{len(report['evidence']) + 1}"
        sanitized = redact_secrets(content)
        report["evidence"].append(
            {
                "id": eid,
                "kind": kind,
                "service": service,
                "observed_at": at or now(),
                "locator": locator,
                "excerpt": sanitized,
                "digest": digest(sanitized),
                "trace_id": trace,
                "why_relevant": why_relevant,
            }
        )
        return eid

    def monitor(state: dict[str, Any]) -> dict[str, Any]:
        evidence(
            "log",
            item["service"],
            f"incident:{item['id']}",
            item["description"],
            item["observed_at"],
            why_relevant="Original alert or webhook payload summary",
        )
        return {"summary": f"{item['severity'].upper()} · {item['service']} · {item['summary']}"}

    def collect(state: dict[str, Any]) -> dict[str, Any]:
        logs = list(observed_clean.get("logs", []))
        spans = list(observed_clean.get("spans", []))
        if telemetry is not None:
            logs.extend(telemetry.query_logs(tenant_id, trace))
            spans.extend(telemetry.query_spans(tenant_id, trace))
        for idx, row in enumerate(logs[:25]):
            evidence(
                "log",
                str(row.get("service", item["service"])),
                f"trace:{trace}/log/{idx}",
                json.dumps(row, sort_keys=True),
                row.get("at"),
                why_relevant="Correlated telemetry log entry",
            )
        if spans:
            report["spans"] = spans[:50]
            evidence(
                "trace",
                item["service"],
                f"trace:{trace}",
                json.dumps(spans[:25], indent=2),
                why_relevant="Correlated distributed trace spans",
            )
        return {
            "logs": logs,
            "summary": f"Collected {len(logs)} logs and {len(spans)} spans for trace {trace[:12]}",
        }

    def hypothesize(state: dict[str, Any]) -> dict[str, Any]:
        hyps, source = propose_hypotheses(
            summary=f"{item['summary']} — {item['description']}",
            evidence_items=report["evidence"],
            fallback_claim=(
                f"Failure reported in {item['service']} on commit {revision[:12]}: {item['summary']}"
            ),
        )
        report["hypotheses"] = hyps
        if hyps:
            report["root_cause"] = {
                "claim": hyps[0]["claim"],
                "status": "hypothesized",
                "evidence_ids": hyps[0]["supporting_ids"],
            }
        return {"summary": f"{len(hyps)} hypothesis ranked ({source})", "logs": state.get("logs", [])}

    def inspect(state: dict[str, Any]) -> dict[str, Any]:
        if not repo_record:
            report["limitations"].append(
                "Repository is not registered for local Git inspection; skipped diff analysis."
            )
            return {"diff": "", "logs": state.get("logs", []), "summary": "No registered repo"}
        inspector = RepoInspector(
            repo_record["local_path"],
            allowed_paths=repo_record.get("allowed_paths") or [],
        )
        diff = inspector.commit_diff(revision)
        if diff:
            evidence(
                "code",
                item["service"],
                f"git:{revision}",
                diff,
                why_relevant=f"Commit diff for {repo_record['owner']}/{repo_record['name']}@{revision[:8]}",
            )
        return {
            "diff": diff,
            "logs": state.get("logs", []),
            "summary": f"Inspected commit {revision[:8]} ({len(diff)} bytes)",
        }

    def reproduce(state: dict[str, Any]) -> dict[str, Any]:
        return {
            **state,
            "summary": "Skipped automated reproduction (no container fixture configured for external repo)",
        }

    def propose(state: dict[str, Any]) -> dict[str, Any]:
        diff_ctx = state.get("diff", "")
        if not diff_ctx or not repo_record:
            return {"summary": "No candidate patch generated (no repository diff available)"}
        candidate, explanation, source = propose_external_patch(
            summary=f"{item['summary']}: {item['description']}",
            diff_context=diff_ctx,
            logs=state.get("logs", []),
            allowed_paths=repo_record.get("allowed_paths") or None,
            max_bytes=max_patch_bytes,
        )
        if not candidate:
            report["limitations"].append(explanation)
            return {"summary": explanation}
        inspector = RepoInspector(
            repo_record["local_path"],
            allowed_paths=repo_record.get("allowed_paths") or [],
        )
        changed_paths = inspector.check_patch_applies(candidate, max_bytes=max_patch_bytes)
        report["patch"] = {
            "id": str(uuid.uuid4()),
            "base_sha": revision,
            "changed_paths": changed_paths,
            "unified_diff": candidate,
            "diff_digest": digest(candidate),
            "source": source,
        }
        report["root_cause"]["claim"] = explanation
        return {"summary": f"Validated candidate patch ({source}) across {len(changed_paths)} file(s)"}

    def verify(state: dict[str, Any]) -> dict[str, Any]:
        return {"summary": "Marked needs_review pending human verification"}

    def node(step: dict[str, Any], fn: Callable[[dict[str, Any]], dict[str, Any]]):
        def execute(state: dict[str, Any]) -> dict[str, Any]:
            run["current_step"] = step["id"]
            run["status"] = {"reproduce": "reproducing", "verify": "verifying"}.get(
                step["id"], "investigating"
            )
            step.update(status="running", at=now(), detail="In progress")
            save(run, None)
            result = fn(state)
            step.update(status="complete", at=now(), detail=result["summary"])
            save(run, None)
            return {**state, **result}

        return execute

    graph = StateGraph(dict)
    prev: Any = START
    fns = (monitor, collect, hypothesize, inspect, reproduce, propose, verify)
    for step, fn in zip(run["steps"], fns, strict=True):
        graph.add_node(step["id"], node(step, fn))
        graph.add_edge(prev, step["id"])
        prev = step["id"]
    graph.add_edge(prev, END)
    try:
        graph.compile().invoke({})
        run.update(status="needs_review", current_step="review", error_class=None, retryable=False)
    except Exception as exc:
        logging.exception("External investigation %s failed", run["id"])
        reason = f"Stopped during {run['current_step']} ({type(exc).__name__})."
        for step in run["steps"]:
            if step["status"] == "running":
                step.update(status="failed", detail=reason, at=now())
        report["verdict"] = "needs_review"
        report["limitations"].append(reason)
        run.update(status="needs_review", error_class=type(exc).__name__, retryable=False)
    save(run, report)

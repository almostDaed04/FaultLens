"""A bounded LangGraph investigation over the three trusted checkout fixtures."""

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from .lab import FAULTS, deploy, digest, git

STEPS = {
    "monitor": "Detect checkout failure",
    "collect": "Correlate logs and trace",
    "inspect": "Inspect the deployment diff",
    "reproduce": "Reproduce the original failure",
    "propose": "Generate a candidate patch",
    "verify": "Run patched checkout and regressions",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_run(item):
    return dict(id=str(uuid.uuid4()), incident_id=item["id"], status="investigating",
                repository_revision=item["repository"]["commit_sha"], workflow_version="checkout-v1",
                current_step="monitor", updated_at=now(),
                steps=[dict(id=key, name=name, status="pending", detail="Queued")
                       for key, name in STEPS.items()])


def pending_gate(case):
    return dict(command_id="checkout-" + case, exit_code=None, passed=False, output="Not executed")


def passed(report):
    v = report["verification"]
    if not v or not report["patch"]:
        return False
    baseline = v["baseline"]
    return (baseline["exit_code"] == 1 and baseline.get("matched_expected_failure") is True
            and v["patched"]["command_id"] == baseline["command_id"]
            and all(v[k]["exit_code"] == 0 and v[k]["passed"] is True
                    for k in ("patched", "regressions"))
            and digest(report["patch"]["unified_diff"]) == report["patch"]["diff_digest"])


class Suggestion(BaseModel):
    file: str
    before: str
    after: str
    explanation: str = Field(min_length=16, max_length=500)


def propose_change(fault, change, observation):
    """The optional model may propose a line edit, never shell commands or arbitrary code."""
    key, model = os.getenv("FAULTLENS_MODEL_KEY"), os.getenv("FAULTLENS_MODEL")
    if key and model:
        endpoint = os.getenv("FAULTLENS_MODEL_URL", "https://api.openai.com/v1/chat/completions")
        try:
            prompt = ("Diagnose this checkout regression. Restore the single changed line. "
                      "Return JSON strings file, before (broken line), after (fixed line), "
                      "explanation (cause and effect). Strip surrounding whitespace.\n"
                      + change + "\n" + json.dumps(observation["logs"]))
            reply = httpx.post(endpoint, timeout=12, headers={"Authorization": "Bearer " + key},
                               json={"model": model, "messages": [{"role": "user", "content": prompt}],
                                     "response_format": {"type": "json_object"}})
            reply.raise_for_status()
            result = Suggestion.model_validate_json(reply.json()["choices"][0]["message"]["content"])
            if (result.file, result.before.strip(), result.after.strip()) == (
                fault.file, fault.regression, fault.original
            ):
                return result.after.strip(), result.explanation, "Model-assisted repair"
        except (httpx.HTTPError, ValueError, TypeError, IndexError, KeyError):
            pass
        source = "Local repair rule (model unavailable or response outside allowed edit)"
    else:
        source = "Local repair rule (no model configured)"
    return fault.original, fault.cause, source


def investigate(item, case, observed, run, runner, save):
    """Persist progress at node boundaries. A restart replays the bounded run from scratch."""
    trace = item["trace_id"]
    revision = run["repository_revision"]
    fault = FAULTS[case]
    report = dict(run_id=run["id"], verdict="needs_review", evidence=[], spans=observed["spans"],
                  root_cause=dict(claim="Investigation incomplete", status="unconfirmed", evidence_ids=[]),
                  patch=None, verification=None, review={"decision": "pending"},
                  limitations=[f"Checkout lab only · {runner.identity} · no production changes."])
    if runner.mode == "local":
        report["limitations"].append("Tests ran in disposable local processes without Docker isolation.")

    def evidence(kind, service, locator, content, at=None):
        eid = f"ev-{len(report['evidence']) + 1}"
        report["evidence"].append(dict(id=eid, kind=kind, service=service, observed_at=at or now(),
                                       locator=locator, excerpt=content, digest=digest(content), trace_id=trace))
        report["root_cause"]["evidence_ids"].append(eid)

    def monitor(state):
        if (observed["trace_id"] != trace or observed["response"].get("error") != fault.signature
                or observed["http_status"] != fault.status):
            raise ValueError("Incident does not match the checkout")
        return {"summary": f"HTTP {fault.status} · {fault.signature} · trace {trace[:12]}"}

    def collect(state):
        services = set()
        for n, row in enumerate(observed["logs"]):
            if row["trace_id"] == trace:
                services.add(row["service"])
                evidence("log", row["service"], f"trace:{trace}/log/{n}",
                         json.dumps(row, sort_keys=True), row["at"])
        if services != {"order", "user", "payment"} or not all(
                span["trace_id"] == trace for span in observed["spans"]):
            raise ValueError("Incomplete trace")
        evidence("trace", "order", f"trace:{trace}", json.dumps(observed["spans"], indent=2),
                 item["observed_at"])
        return {"summary": f"{len(observed['logs'])} logs and {len(observed['spans'])} spans across 3 services"}

    def inspect(state):
        if deploy(root, case) != revision:
            raise ValueError("Fixture revision changed")
        change = git(root, "diff", "HEAD^", "HEAD", "--", fault.file)
        if fault.regression not in change:
            raise ValueError("Deployed change missing")
        evidence("code", fault.file[:-3], f"git:{revision}/{fault.file}", change)
        return {"change": change, "summary": f"Deployment {revision[:8]} changed {fault.file}"}

    def reproduce(state):
        gate, _ = runner.execute(root, case)
        report["verification"] = dict(fixture_id=case, image_digest=runner.identity, baseline=gate,
                                      patched=pending_gate(case), regressions=pending_gate("suite"))
        evidence("test", "order", f"run:{run['id']}/baseline", gate["output"])
        if not gate["matched_expected_failure"]:
            raise ValueError("Expected baseline failure was not reproduced")
        return {**state, "summary": gate["output"]}

    def propose(state):
        replacement, explanation, source = propose_change(fault, state["change"], observed)
        target = root / fault.file
        target.write_text(target.read_text().replace(fault.regression, replacement, 1), newline="\n")
        diff = git(root, "diff", "--", fault.file)
        if not diff or diff != git(root, "diff", "HEAD", "HEAD^", "--", fault.file):
            raise ValueError("Diff outside the single allowed repair")
        git(root, "restore", "--", fault.file)
        report["patch"] = dict(id=str(uuid.uuid4()), base_sha=revision, changed_paths=[fault.file],
                               unified_diff=diff, diff_digest=digest(diff))
        report["root_cause"].update(claim=explanation, status="reproduced")
        report["limitations"].append(source + ". Edits are restricted to the known regression.")
        return {"summary": f"{source} · {fault.file}"}

    def verify(state):
        git(root, "apply", "--check", "-", patch=report["patch"]["unified_diff"])
        git(root, "apply", "-", patch=report["patch"]["unified_diff"])
        if git(root, "diff", "--exit-code", "HEAD^", "--"):
            raise ValueError("Applied tree differs from the expected repair")
        v = report["verification"]
        for name, test in (("patched", case), ("regressions", "suite")):
            gate, _ = runner.execute(root, test)
            v[name] = gate
            evidence("test", "order", f"run:{run['id']}/{name}", gate["output"])
        if not passed(report):
            raise ValueError("Verification gates failed")
        report.update(verdict="verified_for_fixture")
        report["root_cause"]["status"] = "verified_for_fixture"
        return {"summary": "Original checkout passed and all five regression checks passed."}

    def node(step, fn):
        def execute(state):
            run["current_step"] = step["id"]
            run["status"] = {"reproduce": "reproducing", "verify": "verifying"}.get(
                step["id"], "investigating")
            step.update(status="running", at=now(), detail="In progress")
            save(run, None)
            result = fn(state)
            step.update(status="complete", at=now(), detail=result["summary"])
            save(run, None)
            return result
        return execute

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        graph = StateGraph(dict)
        prev = START
        for step, fn in zip(run["steps"], (monitor, collect, inspect, reproduce, propose, verify), strict=True):
            graph.add_node(step["id"], node(step, fn))
            graph.add_edge(prev, step["id"])
            prev = step["id"]
        graph.add_edge(prev, END)
        try:
            graph.compile().invoke({})
            run.update(status="awaiting_review", current_step="review")
        except Exception as exc:
            logging.exception("Investigation %s failed", run["id"])
            reason = f"Stopped during {run['current_step']} ({type(exc).__name__}). Check the API logs."
            for step in run["steps"]:
                if step["status"] == "running":
                    step.update(status="failed", detail=reason, at=now())
            report.update(verdict="needs_review")
            report["limitations"].append(reason)
            run.update(status="needs_review")
        save(run, report)

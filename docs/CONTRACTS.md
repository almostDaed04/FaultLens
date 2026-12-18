# API and event contracts (proposed)

These contracts describe the proposed backend; this repository does not yet implement these endpoints. An HTTP client is implemented in `apps/web`. Its executable [Zod schemas](../apps/web/src/lib/api/schema.ts) and [integration guide](FRONTEND_API.md) define the payloads the current dashboard accepts.

The API returns JSON. UUIDs are the proposed backend identifier format; the frontend accepts opaque string IDs. Timestamps are UTC ISO 8601. Incident and investigation resources have a lifecycle `status`; reports instead have a verification `verdict` and a separate `review.decision`. Breaking changes require a versioned API.

## Control plane

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/incidents` | Ingest a demo alert or failing checkout event; deduplicate by fingerprint and time window |
| `GET` | `/api/v1/incidents` | List incidents with status, severity, service and time filters |
| `GET` | `/api/v1/incidents/{id}` | Get summary, correlation IDs and latest run |
| `POST` | `/api/v1/incidents/{id}/investigations` | Queue one investigation for a pinned repository revision |
| `GET` | `/api/v1/investigations/{run_id}` | Read state, checkpoints and bounded progress |
| `GET` | `/api/v1/investigations/{run_id}/report` | Read evidence, hypothesis, patch and test gates |
| `POST` | `/api/v1/patches/{patch_id}/reviews` | Record authenticated approve/reject decision |

The frontend list adapter sends `limit=100` and an optional `cursor`, and expects `{ "items": Incident[], "next_cursor": string | null }` (`next_cursor` may be omitted at the end). It follows pages itself; current UI filters operate on the returned collection. Server-side filters in the table are planned extensions.

`POST` calls accept an `Idempotency-Key` header. Intake returns `201` for a new incident or `200` for a deduplicated one. Investigation creation returns `202` with a run ID. Review requires a known patch version/digest so a stale UI cannot approve a replaced diff. Approve records a decision only. Authorization is scoped to repository and incident.

### Incident intake example

```json
{
  "source": "demo-checkout",
  "fingerprint": "checkout:payment:duplicate-charge",
  "service": "order",
  "severity": "high",
  "observed_at": "2026-12-13T15:00:00Z",
  "trace_id": "8f59bde129c04d1a9ca50ea6dc993ec3",
  "summary": "Checkout retry created a duplicate payment",
  "repository": {"owner": "example", "name": "checkout-demo", "commit_sha": "0123456789abcdef0123456789abcdef01234567"},
  "labels": {"environment": "demo", "scenario": "idempotency"}
}
```

Do not accept arbitrary clone URLs, shell commands or container images in incident intake. Resolve an allowlisted repository and fixture server-side.

### Investigation response example

```json
{
  "id": "7f0f3b94-2ed8-4ee5-a0d6-39b29dfc0abc",
  "incident_id": "ec499f17-5375-4da5-9d84-6a111ad5bb12",
  "status": "verifying",
  "repository_revision": "0123456789abcdef0123456789abcdef01234567",
  "workflow_version": "mvp-1",
  "current_step": "verify",
  "updated_at": "2026-12-13T15:03:00Z",
  "steps": [
    {
      "id": "reproduce",
      "name": "Reproduce failure",
      "status": "complete",
      "detail": "Expected failure reproduced at the pinned revision.",
      "at": "2026-12-13T15:02:00Z"
    },
    {
      "id": "verify",
      "name": "Verify patch",
      "status": "running",
      "detail": "Running the fixture and regression suite."
    }
  ]
}
```

Public incident/investigation status values are `detected`, `investigating`, `reproducing`, `verifying`, `awaiting_review`, `resolved` and `needs_review`. Step statuses are `pending`, `running`, `complete` and `failed`. Internal workflow states must be mapped into this contract. Starting an investigation returns `{ "id": "run-id" }`; recording a review returns `{ "decision": "approve", "created_at": "2026-12-13T15:05:00Z" }` (or `reject`).

### Report shape

```json
{
  "run_id": "7f0f3b94-2ed8-4ee5-a0d6-39b29dfc0abc",
  "verdict": "verified_for_fixture",
  "root_cause": {
    "claim": "The payment handler stopped reusing a previous charge for a repeated idempotency key.",
    "status": "supported_by_reproduction",
    "evidence_ids": ["ev-trace-1", "ev-log-2", "ev-code-3", "ev-test-4"]
  },
  "evidence": [
    {
      "id": "ev-log-2",
      "kind": "log",
      "service": "payment",
      "trace_id": "8f59bde129c04d1a9ca50ea6dc993ec3",
      "locator": "loki://demo/payment/record-id",
      "observed_at": "2026-12-13T15:00:00Z",
      "excerpt": "duplicate payment for checkout key",
      "digest": "sha256:<artifact-hash>"
    }
  ],
  "patch": {
    "id": "f2932745-4a59-4bd6-b8e0-a5487b2dac86",
    "base_sha": "0123456789abcdef0123456789abcdef01234567",
    "diff_digest": "sha256:<diff-hash>",
    "changed_paths": ["services/demo/payment/handler.py"],
    "unified_diff": "<reviewable diff>"
  },
  "verification": {
    "fixture_id": "duplicate-charge-v1",
    "image_digest": "sha256:<image-hash>",
    "baseline": {"command_id": "test-payment-idempotency", "exit_code": 1, "matched_expected_failure": true},
    "patched": {"command_id": "test-payment-idempotency", "exit_code": 0, "passed": true},
    "regressions": {"command_id": "test-demo-suite", "exit_code": 0, "passed": true}
  },
  "limitations": ["Verified only against the local fixture and selected tests."],
  "review": {"decision": "pending"}
}
```

Example values are illustrative; locators and hashes must come from real runs. Valid verdicts: `unverified`, `needs_review`, `verified_for_fixture`. Never infer `verified_for_fixture` from a model response.

## Internal events

```text
IncidentDetected {event_id, incident_id, fingerprint, trace_id, observed_at}
InvestigationQueued {event_id, run_id, incident_id, repository_revision}
StepCompleted {event_id, run_id, step, artifact_ids[], completed_at}
InvestigationFinished {event_id, run_id, verdict, report_id}
ReviewRecorded {event_id, patch_id, diff_digest, actor, decision, created_at}
```

Commit state and an outbox event in the same database transaction, then let a dispatcher publish the event and retry failed deliveries. Merely writing state before publishing leaves a crash window between the two operations. Consumers deduplicate by `event_id` and enforce valid state transitions. Avoid using Redis messages as the only record of progress.

## Telemetry correlation

Every demo request propagates W3C trace context. JSON log fields: `timestamp`, `service`, `environment`, `trace_id`, `span_id`, `request_id`, `level`, `event`, `error_type`. Do not log card data, access tokens, raw customer details or entire request bodies. The report references stable telemetry locators and includes a digest of relevant excerpts.

## Runner contract

Input is a server-resolved `fixture_id`, `repository_revision`, `command_id`, optional validated unified diff, and limits. Output is `exit_code`, `matched_expected_failure`, test counts, elapsed time, sanitized stdout/stderr digest and artifact locations. The API never accepts a client-provided shell command. Apply the patch in a disposable worktree. Run baseline and patched checks in separate clean containers at the same pinned base commit.

## Review contract

```json
{
  "decision": "approve",
  "diff_digest": "sha256:<diff-hash>",
  "comment": "Reviewed the patch and fixture-level test result."
}
```

Reject stale digests with `409 Conflict`. A review event is append-only. The UI must show the exact diff and all failed or skipped gates before enabling approval.

# Checkout lab API

The [FastAPI implementation](../services/api/main.py) serves JSON at `http://127.0.0.1:8000/api/v1`. Browse interactive requests at [Swagger UI](http://127.0.0.1:8000/docs). The [frontend schemas](../apps/web/src/lib/api/schema.ts) define the fields consumed by the dashboard.

## Operations

| Method | Relative path | Result |
| --- | --- | --- |
| GET | `/health` | Runner identity, model configuration flag and lab capability |
| POST | `/incidents` | Execute one allowlisted checkout scenario and return a new incident with HTTP 201 |
| GET | `/incidents` | Latest first, optional integer `limit` from 1 to 100 and optional `cursor` from the preceding page |
| GET | `/incidents/{id}` | Current status, trace ID, pinned fixture revision and latest run ID |
| POST | `/incidents/{id}/investigations` | Queue a fresh investigation at the incident revision and return HTTP 202 with `{ "id": "run-id" }` |
| GET | `/investigations/{run_id}` | Current step and progress |
| GET | `/investigations/{run_id}/report` | Evidence, patch, verification, limitations and decision. Returns 409 while work is in progress. |
| POST | `/patches/{patch_id}/reviews` | Record a decision and return HTTP 201 with the decision and `created_at` |
| GET | `/patches/{patch_id}/reviews` | Append-only review audit trail for the patch |
| GET | `/patches/{patch_id}/diff` | Plain-text unified diff (`text/x-diff`) |
| GET | `/investigations/{run_id}/evidence` | Persisted normalized evidence rows for the run |
| GET | `/investigations/{run_id}/hypotheses` | Ranked hypotheses linked to evidence IDs |
| GET | `/investigations/{run_id}/executions` | Recorded baseline/patched/regression execution gates |
| GET | `/incidents/{id}/stream` | Server-Sent Events (`event: update`) live progress stream |
| POST | `/telemetry/logs` / `/telemetry/traces` | Ingest structured or OTLP/JSON logs and spans (redacted) |
| GET | `/telemetry/traces/{trace_id}` | Correlated logs and spans from local DB, Loki, and Jaeger |
| POST | `/webhooks/github` | HMAC-SHA256 verified GitHub `workflow_run` / `deployment_status` webhook routed to owning tenant |
| GET/POST/DELETE | `/repositories` | Manage allowlisted local Git repositories (admin write) |
| POST | `/auth/register`, `/auth/login`, `/auth/logout` | User registration, HS256 JWT login, and immediate `jti` token revocation |
| GET | `/auth/me` | Current authenticated principal (role, tenant, auth type) |
| GET/POST/DELETE | `/auth/api-keys` | Manage revocable `X-API-Key` credentials (admin only) |
| GET | `/audit` | Append-only tenant audit log (reviewer/admin) |
| GET/POST | `/outbox`, `/outbox/{id}/retry` | Inspect and retry transactional outbox events (admin only) |
| POST | `/admin/retention` | Prune expired tokens, old telemetry, dispatched outbox rows, and stale idempotency keys |
| GET | `/ready` | Readiness probe checking DB and queue connectivity |
| GET | `/metrics` | Prometheus text exposition metrics |

In default `FAULTLENS_AUTH_MODE=local`, requests on loopback run without login as the local `default` tenant admin. Set `FAULTLENS_AUTH_MODE=required` (and `FAULTLENS_JWT_SECRET`) to enforce Bearer JWT or `X-API-Key` auth, RBAC (`viewer`, `reviewer`, `admin`), and tenant isolation. Auth and webhook endpoints are rate-limited (`FAULTLENS_RATE_LIMIT_PER_MIN`, HTTP 429). The client cannot supply arbitrary code, image names, clone URLs or shell commands.

## Run a checkout

```bash
curl -sS http://127.0.0.1:8000/api/v1/incidents \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: checkout-retry-01' \
  -d '{"scenario":"retry","auto_investigate":true}'
```

Valid scenarios are `retry`, `timeout` and `schema`. Automatic investigation defaults to true. With a manual trigger, start the run by posting `{ "repository_revision": "<incident.repository.commit_sha>" }` to the investigation endpoint.

All POST operations require an `Idempotency-Key` of 1–128 characters. Use a fresh key for each intended action. Reusing the key and payload returns the original stored response. A different request with the same key returns 409. Retrying checkout may re-exercise the disposable fixture, but only one incident and initial run are stored per key. There is no deduplication across distinct keys.

The list response contains `items` and a nullable `next_cursor`. For a subsequent page, pass the returned cursor unchanged. The dashboard filters the loaded results locally.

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
    "evidence_ids": ["ev-log-2"]
  },
  "evidence": [
    {
      "id": "ev-log-2",
      "kind": "log",
      "service": "payment",
      "trace_id": "8f59bde129c04d1a9ca50ea6dc993ec3",
      "locator": "trace:8f59bde129c04d1a9ca50ea6dc993ec3/log/2",
      "observed_at": "2026-12-13T15:00:00Z",
      "excerpt": "duplicate payment for checkout key",
      "digest": "sha256:<artifact-hash>"
    }
  ],
  "patch": {
    "id": "f2932745-4a59-4bd6-b8e0-a5487b2dac86",
    "base_sha": "0123456789abcdef0123456789abcdef01234567",
    "diff_digest": "sha256:<diff-hash>",
    "changed_paths": ["payment.py"],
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

The abbreviated example illustrates the response schema. A complete lab report includes measured `spans`, the deployed Git change, captured service logs and test output. `image_digest` holds the resolved Docker image ID in Docker mode or a `local-python:<version>` execution label in local mode. The example hashes are placeholders.

## Review contract

```json
{
  "decision": "approve",
  "diff_digest": "sha256:<diff-hash>",
  "comment": "Reviewed the patch and fixture-level test result."
}
```

The comment must contain 8 to 2,000 characters after trimming. A stale digest, an outdated run or an already reviewed patch returns 409. Approval also requires the same pinned base SHA and all verification gates. Approval closes the lab incident. Rejection leaves it in `needs_review`. Neither decision changes the application source or triggers deployment.

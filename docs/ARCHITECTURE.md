# System architecture

This document describes the proposed backend and execution architecture for FaultLens. The repository now includes an implemented Next.js frontend in `apps/web`, with explicit demo mode and a typed HTTP adapter. The backend, agents, telemetry pipeline and runner remain unimplemented. See the [README system design](../README.md#system-design) for the component overview and the [frontend integration guide](FRONTEND_API.md) for the current UI contract.

## Design principles

1. **Evidence first.** Agents cite persisted records or code lines and state uncertainty.
2. **Reproduce before claiming a root cause.** A plausible explanation is a hypothesis until the baseline fails in the expected way.
3. **Verify against the baseline.** A successful test on a patched tree means little unless the same test failed on the pinned original revision.
4. **Human controlled change.** The worker can propose a patch but cannot merge, deploy or mutate a production service.
5. **Deterministic demo.** Known fixtures and bounded commands keep the hackathon demonstration reliable.

## Component topology

```mermaid
flowchart TB
  subgraph Demo["Demo application"]
    U["User service"]
    O["Order service"]
    P["Payment service"]
    O --> U
    O --> P
  end
  Demo --> C["OpenTelemetry collector"]
  C --> L["Loki"]
  C --> J["Jaeger"]
  C --> M["Prometheus (later)"]
  L --> W["Investigation worker"]
  J --> W
  H["GitHub / pinned commit"] --> W
  A["FastAPI control plane"] --> D[("PostgreSQL")]
  D -->|"Transactional outbox"| DIS["Job dispatcher"]
  DIS --> Q["Redis-backed job queue"]
  Q --> W
  W --> X["Container runner"]
  W --> D
  F["Next.js dashboard"] --> A
```

**Control plane.** FastAPI authenticates requests, creates incidents, exposes progress and reports, and records developer decisions. The API never runs code directly during an HTTP request.

**Worker.** A job reads an incident snapshot and advances a LangGraph state machine. Select a job framework such as RQ or Celery for Redis-backed delivery; Redis alone is not the worker implementation. Each node writes artifacts and status to PostgreSQL. Jobs are idempotent by `incident_id + revision + workflow_version`; retries must not create duplicate patches or approvals.

**Evidence stores.** OpenTelemetry propagates `trace_id` through the demo services. Loki stores structured logs; Jaeger stores traces. Evidence rows hold source, timestamp, trace ID, service, immutable record locator, excerpt/hash and collection time. PostgreSQL stores the incident record, workflow checkpoint, hypothesis, patch and review events. Avoid stuffing full log streams into LLM prompts.

**Sandbox.** A runner checks out an exact commit into a disposable container, applies only an allowlisted diff and executes fixed, allowlisted commands with CPU/memory/time limits. It returns exit code, test names, sanitized output and artifact hashes. It has no production credentials. Disable network for the test container where the fixture permits it, run as a non-root user and mount the source read-only except for a disposable working copy.

## Incident flow

```mermaid
stateDiagram-v2
  [*] --> detected
  detected --> collecting
  collecting --> hypothesizing
  hypothesizing --> inspecting_code
  inspecting_code --> reproducing
  reproducing --> proposing: baseline matches
  reproducing --> needs_review: no reliable reproduction
  proposing --> verifying
  verifying --> awaiting_approval: gates pass
  verifying --> needs_review: gates fail
  awaiting_approval --> approved: developer approves
  awaiting_approval --> rejected: developer rejects
  needs_review --> [*]
  approved --> [*]
  rejected --> [*]
```

The diagram uses **internal workflow states**, not literal API enum values. Map them to the frontend's public lifecycle values: `detected`, `investigating`, `reproducing`, `verifying`, `awaiting_review`, `resolved` and `needs_review`. Keep approval/rejection in the report's separate `review.decision` field (`pending`, `approve`, `reject`). The backend must define when an incident is resolved; review approval alone is not evidence of deployed remediation.

`approved` means the developer approved the proposed diff. It does **not** imply deployment or merge. Every terminal result has a report with evidence and explicit gate outcomes. A worker error enters `needs_review` with an error class and retryability flag, never a fabricated success.

### LangGraph nodes and inputs

| Node | Input | Output | Exit gate |
| --- | --- | --- | --- |
| Intake | Alert or failing checkout event | Incident, time window, correlation IDs | Deduplicate by fingerprint/window |
| Collect | Incident and trace ID | Bounded logs, spans and service map | At least one attributable failure record |
| Hypothesize | Evidence bundle | Ranked hypotheses with evidence IDs and counterevidence | Structured output validates |
| Repository inspect | Hypotheses, pinned SHA | File/line refs, relevant diff and candidate tests | Paths confined to approved repository |
| Reproduce | Fixture, pinned SHA | Baseline test command and result | Expected failure assertion matches |
| Propose | Baseline result and code context | Minimal diff and explanation | Diff parses and touches allowlisted paths |
| Verify | Diff, same fixture and SHA | Patched test result and regression results | Baseline fails; patched test passes; regressions pass |
| Review | Report and diff | Developer approval/rejection event | Explicit authenticated decision |

A hypothesis can lead back from reproduction to code inspection for one bounded retry. Limit total attempts, tokens, code files, test time and patch size. Exhaustion becomes `needs_review` with the observed evidence.

### Shared workflow state

```text
incident_id
workflow_version
status
alert_fingerprint
time_window
trace_ids[]
repository {owner, name, commit_sha}
evidence_refs[]
hypotheses[] {claim, confidence, supporting_refs[], counter_refs[]}
candidate {paths[], test_id, fixture_id}
baseline {command_id, exit_code, matched_expected_failure, artifacts[]}
patch {unified_diff, changed_paths[], rationale}
verification {patched_test, regression_tests[], gate_results[]}
review {decision, actor, timestamp}
limits {attempts_remaining, deadline}
```

The graph checkpoint is persisted after each node. Confidence helps rank leads; it is never used as a substitute for a successful reproduction. An LLM response is untrusted input and must pass schema, path, command and size checks.

## Data model

| Entity | Core fields | Relationship |
| --- | --- | --- |
| `incidents` | id, fingerprint, severity, status, first_seen, last_seen, repository, revision | One incident has many runs |
| `investigation_runs` | id, incident_id, graph_version, status, started_at, completed_at, checkpoint | One run has artifacts |
| `evidence` | id, run_id, kind, service, trace_id, event_time, locator, digest, excerpt | Referenced by hypotheses |
| `hypotheses` | id, run_id, claim, rank, confidence, supporting_ids, counter_ids | Tested by reproduction |
| `execution_results` | id, run_id, phase, command_id, fixture_id, revision, exit_code, matched, artifact_refs | Baseline or patched |
| `patches` | id, run_id, base_sha, diff, diff_digest, changed_paths, status | One proposed patch per attempt |
| `review_events` | id, patch_id, actor, decision, created_at | Append-only audit trail |

The proposed backend uses UUIDs for resource identifiers and UTC ISO 8601 timestamps. The current frontend treats IDs as opaque strings; its exact payload requirements live in [`schema.ts`](../apps/web/src/lib/api/schema.ts). Store raw telemetry in its source backend with retention limits. Preserve hashes and minimal excerpts in the report; if source telemetry expires, the report must say that its locator is no longer available.

## Evidence and success gates

Each finding includes `kind`, `source`, `locator`, `observed_at`, `excerpt` and `why_relevant`. The dashboard links findings to a trace/span, log entry, code commit/path/line or test artifact. Do not present invented line numbers or log excerpts as evidence.

A patch is **verified for the fixture** only if:

- The baseline test fails with the expected failure signature at the pinned commit.
- The same fixture passes with the proposed patch applied to that commit.
- The defined regression suite passes in the patched container.
- The diff is valid, confined to approved paths and shown to the developer.
- Both runs record command ID, fixture ID, image digest, exit code and output digest.

This is bounded evidence for a specific fixture; it does not prove a universal production fix. If any condition fails, mark `unverified` or `needs_review` and display the reason.

## Security and operational boundaries

- Ingest demo telemetry or read-only production connectors only; never send raw credentials, tokens or customer PII to the model.
- Redact secrets before storage, display and prompt construction. Apply per-user authorization to incidents and repository access.
- Pin repository commit, container image and fixture. Validate GitHub webhook signatures when webhooks are added.
- Treat repository files, logs and LLM output as untrusted content. They cannot modify allowed commands or override policy.
- Require an explicit authenticated review event before any future PR creation or patch application.
- Put queue jobs behind per-incident locking, idempotency keys, deadlines and capped retries. Expose failures and partial results.
- Retain audit events; define telemetry and artifact retention separately. Avoid storing copies of sensitive production payloads.
- For a later production deployment, use isolated workers with no host Docker socket or production network access. The local MVP Docker setup is a demo trust boundary, not a hardened multitenant sandbox.

## Future evolution

After the vertical slice works, add Prometheus metrics and Grafana, pgvector retrieval for larger codebases, GitHub PR creation after review, multiple languages, external observability providers, tenant isolation and policy-driven incident routing. These additions should preserve the same evidence and verification gates.

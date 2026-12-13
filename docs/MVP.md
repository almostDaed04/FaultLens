# Hackathon MVP plan

**Goal:** demonstrate one reliable checkout incident from injected failure through evidence-backed, tested patch proposal in 24–48 hours. The project currently contains a plan, not a runnable implementation.

## Minimum vertical slice

Use a local Docker Compose stack: User, Order and Payment services; PostgreSQL; Redis; OpenTelemetry collector; Loki; Jaeger; FastAPI; worker; and Next.js. Keep the demo business logic small. Seed a payment idempotency fixture where a retry triggers a duplicate charge; expose a deterministic failing test.

The worker can use an LLM for a structured hypothesis and diff proposal, but telemetry retrieval, repository reads and test results must come from actual tools. Keep a deterministic fallback fixture for the live presentation if the LLM endpoint is unavailable; label fallback output clearly.

## Work packages

| Priority | Deliverable | Completion check |
| --- | --- | --- |
| P0 | Demo services and failure fixture | Checkout succeeds on the clean revision; retry fails on the deliberately broken revision |
| P0 | Trace and structured logs | One `trace_id` connects order and payment spans and log records |
| P0 | Incident intake and persistence | Repeated matching alerts deduplicate; dashboard can read one incident |
| P0 | Investigation graph | Collect → hypothesize → inspect → reproduce → propose → verify checkpoints persist |
| P0 | Runner and test gates | Baseline fails for expected reason; patched fixture and regression suite pass or report failure |
| P0 | Review UI | Developer sees evidence, exact diff, results and approve/reject controls |
| P1 | Two additional fixtures | Timeout and schema mismatch yield separate, reproducible incident reports |
| Later | Metrics anomaly detection, pgvector, automated PRs | Not necessary for the first complete demo |

## Suggested build order

### Hours 0–8: deterministic demo

- Implement `POST /checkout` in Order, backed by User and Payment.
- Introduce a small payment idempotency regression in a separate pinned fixture revision.
- Write a regression test asserting one charge for two requests with the same idempotency key.
- Make clean and broken behaviors reproducible with fixed seed data.

### Hours 8–16: evidence and backend

- Add OpenTelemetry propagation and JSON logs containing `service`, `trace_id`, `request_id`, `error_type` and timestamp.
- Run collector, Loki and Jaeger locally. Save an incident from a failing test or explicit alert webhook.
- Implement incident list/detail/report endpoints and durable PostgreSQL records.

### Hours 16–28: investigation and verification

- Implement LangGraph nodes with typed state and bounded tool access.
- Pin repository revision; capture the failing baseline in a disposable container.
- Generate a unified diff touching only the demo service or tests.
- Apply it to a fresh copy of the same revision and run the reproduction test plus regression suite.

### Hours 28–40: dashboard and polish

- Show a timeline, service trace, linked evidence, hypotheses, baseline test, diff and verification results.
- Store an explicit approve/reject decision without automatically applying code.
- Add timeout and schema fixtures if the core path is stable.

### Hours 40–48: rehearsal

- Reset the demo and perform the flow from a clean start twice.
- Test one failure mode: invalid patch, unavailable LLM or failed runner must show `needs_review`, never `verified`.
- Record exact start commands, environment variables and sample output after the implementation exists.

## Demo script

1. Start the Compose stack and open the incident dashboard.
2. Trigger the idempotency regression with the same checkout key twice.
3. Open the incident and follow the trace from Order to Payment.
4. Show log and code evidence linked to the pinned revision.
5. Show a failing baseline test in a container.
6. Show the proposed diff and patched test/regression results.
7. Approve or reject the diff in the UI; explain that approval does not deploy it.

## Acceptance criteria

- A fresh teammate can start the stack and reproduce the broken checkout using written commands.
- The incident carries a real trace ID that appears in at least two services.
- Every root-cause claim includes at least one source locator and a relevant code path.
- Baseline failure signature matches the observed symptom.
- Patched test and regression suite outcomes are recorded with the same fixture and pinned revision.
- A failed verification is visibly marked unverified.
- No write to the demo repository or deployment occurs merely because an agent proposed a fix.
- The demo can be reset and rerun without manual database edits.

## Scope discipline

Start with one known repository and one controlled runtime. Do not advertise general production autonomy from a scripted local fixture. Prefer one end-to-end path over six independent chat agents. LangGraph nodes are logical responsibilities; they can run in one Python worker process. Add complexity only when a measured need appears.

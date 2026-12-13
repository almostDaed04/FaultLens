# FaultLens

**From Production Failure to Verified Fix — Autonomously.**

FaultLens is a proposed developer tool for investigating production-like incidents across microservices. It correlates logs, traces and recent code changes; attempts to reproduce a failure; proposes a patch; and verifies the patch before a developer decides whether to apply it.

> **Status: architecture and hackathon MVP plan.** This repository currently contains documentation, not a running platform. No autonomous investigation, test execution or remediation is implemented yet.

## The problem

A checkout failure can originate in a payment timeout, an order-service regression or an unexpected response from another service. Monitoring identifies symptoms, but engineers still spend time finding the failing request, reviewing code changes, reproducing the bug and proving a fix works.

FaultLens organizes that work into one evidence-backed incident report.

## Proposed workflow

```mermaid
flowchart LR
  A["Failure signal"] --> B["Correlate evidence"]
  B --> C["Inspect repository"]
  C --> D["Reproduce"]
  D --> E["Propose patch"]
  E --> F["Verify"]
  F --> G["Developer review"]
```

The LangGraph workflow stores an incident ID, evidence references, hypotheses, repository revision, reproduction result, proposed diff and verification results. Each stage emits an auditable artifact. A hypothesis is shown as **unverified** until a matching reproduction succeeds; a fix is shown as **verified** only when the original failure reproduces before the patch and passes after it, with required regression tests passing.

## Hackathon demo

The first target is a local e-commerce system with **User**, **Order** and **Payment** services. The demo induces a checkout failure, captures its trace and logs, locates the relevant code, reproduces the bug in an isolated container, proposes a patch and runs the same test with and without the patch. A developer reviews the diff in the dashboard; FaultLens does not deploy or merge it.

Three planned failure fixtures:

| Scenario | Symptom | Expected investigation |
| --- | --- | --- |
| Payment timeout | Checkout returns an upstream timeout | Trace connects the order request to a slow payment call |
| Idempotency regression | Retried checkout creates duplicate charges | A recent payment code change and duplicate event identify the cause |
| Response schema mismatch | Order service returns HTTP 500 | Trace and contract test reveal an incompatible payment response |

The **idempotency regression** is the primary live demo. The other two fixtures make the investigation repeatable and demonstrate more than one failure pattern.

## Architecture at a glance

```mermaid
flowchart TB
  UI["Next.js dashboard"] --> API["FastAPI control plane"]
  API --> DB[("PostgreSQL")]
  API --> Q["Redis job queue"]
  Q --> W["LangGraph worker"]
  W --> L["Loki logs"]
  W --> T["Trace backend"]
  W --> R["Pinned repository snapshot"]
  W --> S["Isolated Docker runner"]
  W --> AI["LLM provider"]
  W --> DB
  APP["User · Order · Payment"] --> O["OpenTelemetry collector"]
  O --> L
  O --> T
```

The API accepts incident signals and serves status/report data. Workers execute the investigation outside the request path. Telemetry stores retain raw records; PostgreSQL stores incident state and immutable references to evidence. The isolated runner gets a fixed repository commit and a narrow, time-limited test command. The LLM proposes hypotheses and diffs, while tools produce the evidence and test outcomes.

See [Architecture](docs/ARCHITECTURE.md) for boundaries, state transitions, data model and security controls; [MVP plan](docs/MVP.md) for the 24–48-hour build order and demo acceptance criteria; and [Contracts](docs/CONTRACTS.md) for API, event and report shapes.

## Proposed stack

| Layer | MVP choice | Purpose |
| --- | --- | --- |
| UI | Next.js, React, Tailwind CSS | Incident list, trace context, evidence, diff and approval view |
| API and worker | Python, FastAPI, LangGraph | Incident intake and stateful investigation |
| Persistent state | PostgreSQL | Incidents, runs, hypotheses, evidence references, decisions |
| Jobs | Redis | Queue investigation requests; PostgreSQL remains source of truth |
| Telemetry | OpenTelemetry, Loki, Jaeger | Correlated logs and traces for the demo |
| Execution | Docker | Isolated reproduction and verification |
| AI | Gemini or OpenAI adapter | Structured hypotheses and patch proposals |
| Repository | GitHub | Source revision and future PR integration |

Prometheus metrics, Grafana dashboards, pgvector retrieval and production deployment are **later enhancements**. The MVP should first demonstrate a trustworthy end-to-end path with a small, known codebase.

## Intended repository layout

```text
apps/web/                    # Next.js dashboard
services/api/                # FastAPI routes and persistence
services/worker/             # LangGraph investigation workflow
services/demo/user/          # Demo user service
services/demo/order/         # Demo order service
services/demo/payment/       # Demo payment service and failure fixtures
packages/contracts/          # Shared schemas and typed API client
infra/compose.yaml           # Local Postgres, Redis, telemetry, services
tests/e2e/                   # Incident-to-verification demo checks
docs/                       # Architecture, contracts, MVP plan
```

These paths describe the planned implementation; they have not been created yet.

## Quality bar

- Every conclusion links to concrete log, trace, code or test evidence.
- A report exposes uncertainty and stops when evidence is insufficient.
- Reproduction and verification use the same pinned commit and controlled fixture.
- Tests run in a container with no production credentials or write access.
- Applying a patch or opening a PR requires an explicit developer action.
- Investigation state is durable so a failed worker can resume or be retried safely.

## Build stages

1. Implement a deterministic three-service demo and one failing checkout test.
2. Instrument requests with a shared trace ID and ingest signals into FastAPI.
3. Add the investigation graph and evidence-backed report.
4. Add a constrained Docker runner, baseline reproduction and patch verification.
5. Build the dashboard, developer review gate and two more failure fixtures.

The precise endpoints, state transitions and test gates are documented in [docs/](docs/). Contributions should begin with one vertical slice that can be run locally and observed end to end.

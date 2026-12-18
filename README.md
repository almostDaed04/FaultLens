<div align="center">

# FaultLens

### Autonomous AI Production Incident Investigator

**From Production Failure to Verified Fix — Autonomously.**

An agentic investigation platform designed to connect production signals, source code, reproducible failures, and tested patch proposals in one developer workflow.

![Stage: Architecture & Design](https://img.shields.io/badge/stage-architecture_%26_design-2563eb?style=flat-square)
![Focus: Agentic AI](https://img.shields.io/badge/focus-agentic_AI-7c3aed?style=flat-square)
![Domain: Developer Tools](https://img.shields.io/badge/domain-developer_tools-0891b2?style=flat-square)
![Approach: Evidence First](https://img.shields.io/badge/approach-evidence_first-059669?style=flat-square)

[Architecture](docs/ARCHITECTURE.md) · [API & Event Contracts](docs/CONTRACTS.md) · [MVP Build Plan](docs/MVP.md) · [Frontend integration](docs/FRONTEND_API.md)

</div>

---

## Overview

Production incidents rarely arrive with a clear explanation. A failed checkout may involve an upstream timeout, a contract mismatch, or a regression introduced several deployments earlier. Engineers must reconstruct the request, correlate telemetry, inspect code, reproduce the failure, and validate a fix.

**FaultLens is designed to coordinate that investigation from the first failure signal to a reviewable patch.** Specialized agents work with actual logs, distributed traces, repository snapshots, and test artifacts. Each stage produces evidence that the developer can inspect.

The intended result is a single incident report that answers four questions:

- **What failed?** The affected request, service, and observed behavior.
- **Why did it fail?** A root-cause hypothesis connected to telemetry and code.
- **Can we reproduce it?** A controlled baseline test with the expected failure.
- **Does the patch resolve it?** Results from the same fixture after the change, alongside regression tests.

> [!NOTE]
> **Project status — frontend and architecture.** A working Next.js frontend now lives in `apps/web` with an explicitly labeled illustrative demo mode and a typed HTTP adapter. The backend, agents, observability ingestion and execution infrastructure are still proposed. The demo does not run real investigations or tests.

## Investigation workflow

| Stage | Responsibility | Reviewable output |
| :--- | :--- | :--- |
| **01 · Detect** | Accept a failure event and establish the incident context | Incident record, affected service, time window, trace IDs |
| **02 · Investigate** | Correlate logs and spans across services | Evidence bundle and ranked hypotheses |
| **03 · Inspect** | Examine relevant code and recent changes at a pinned revision | Commit, file, and line references |
| **04 · Reproduce** | Execute a controlled failure fixture in an isolated environment | Baseline test result and failure signature |
| **05 · Propose** | Generate a minimal patch against the reproduced failure | Unified diff, rationale, and expected impact |
| **06 · Verify** | Repeat the fixture and execute the required regression suite | Before/after results and verification gates |
| **07 · Review** | Present the evidence and exact patch for a developer decision | Recorded approval or rejection |

Every conclusion must remain traceable to a source. When reproduction is inconclusive or verification fails, the workflow reports the limitation and requests review.

## System architecture

FaultLens separates incident intake, investigation execution, and code verification. FastAPI serves the control plane; a LangGraph worker runs investigations asynchronously; a dedicated runner executes reproduction and verification jobs.

```mermaid
flowchart TB
  subgraph Control["Control plane"]
    UI["Next.js dashboard"] --> API["FastAPI"]
    API --> DB[("PostgreSQL")]
    API --> Q["Redis queue"]
  end

  Q --> W["LangGraph investigation worker"]
  W --> DB

  subgraph Context["Investigation context"]
    T["Logs and traces"]
    R["Pinned repository snapshot"]
    L["LLM provider"]
  end

  W --> T
  W --> R
  W --> L
  W --> S["Isolated Docker runner"]
  S --> A["Test results and artifacts"]
  A --> W
```

| Boundary | Responsibility |
| :--- | :--- |
| **Dashboard** | Incident history, investigation progress, evidence, patch review, and decisions |
| **Control plane** | Incident intake, authorization, deduplication, durable records, and report access |
| **Investigation worker** | Stateful orchestration, evidence collection, repository analysis, and patch proposals |
| **Telemetry layer** | Correlated logs and traces from the instrumented demo services |
| **Execution runner** | Bounded test execution against an exact repository revision and controlled fixture |
| **Persistence layer** | Investigation checkpoints, evidence references, patch metadata, and review events |

PostgreSQL is the source of truth for investigation state. Redis carries background work. Raw telemetry remains in its observability backend, while reports retain relevant references, excerpts, and artifact digests.

### Agent responsibilities

The architecture defines six logical agent roles. These can run as nodes within one worker process for the MVP.

| Agent | Primary responsibility | Required evidence |
| :--- | :--- | :--- |
| **Monitoring** | Normalize incoming failure signals and create incidents | Alert or failed request record |
| **Investigation** | Correlate symptoms and evaluate possible causes | Logs, spans, and supporting or conflicting observations |
| **Repository** | Locate relevant functions, dependencies, and changes | Repository revision and code references |
| **Reproduction** | Test the suspected failure under controlled conditions | Baseline execution artifacts |
| **Fix** | Propose a scoped modification with an explanation | Diff tied to the reproduced failure |
| **Verification** | Evaluate the patch against the fixture and regression suite | Recorded test outcomes and gate results |

LangGraph coordinates shared state, conditional transitions, bounded retries, and the review boundary. Model outputs propose hypotheses and changes; execution tools supply the test results.

## Verification model

A patch earns the verdict **`verified_for_fixture`** only when all required gates pass:

1. **Baseline reproduction:** the original revision fails with the expected failure signature.
2. **Controlled comparison:** the patched run uses the same base commit, fixture, and execution environment.
3. **Failure resolution:** the reproduction test passes after applying the proposed diff.
4. **Regression coverage:** the required regression suite passes.
5. **Traceability:** the report includes the exact diff, commands, artifact references, and results.

```mermaid
flowchart TD
  B{"Expected baseline failure?"}
  B -->|Yes| P["Apply proposed diff to a fresh copy"]
  B -->|No| R["Needs review"]
  P --> T{"Fixture and regression gates pass?"}
  T -->|Yes| V["Verified for fixture"]
  T -->|No| R
  V --> H["Developer reviews exact diff"]
```

Verification establishes evidence for the tested fixture and selected suite. It does not establish that every production condition has been covered. Developer approval records a decision; it does not imply that a patch has been merged or deployed.

## Hackathon demonstration

The MVP targets a small e-commerce application with **User**, **Order**, and **Payment** services. Requests carry shared trace context so an incident can be followed across service boundaries.

The primary scenario introduces an **idempotency regression**: repeating a checkout request with the same key creates a duplicate charge. FaultLens is intended to connect the failure to payment-service telemetry and a relevant code change, reproduce it, propose a correction, and verify the result.

| Planned scenario | Observed symptom | Investigation focus |
| :--- | :--- | :--- |
| **Idempotency regression** | Retried checkout creates duplicate charges | Payment handling, recent changes, and a repeat-request test |
| **Payment timeout** | Checkout fails while awaiting payment | Cross-service timing and upstream timeout behavior |
| **Response schema mismatch** | Order service returns HTTP 500 | Incompatible payment response and contract validation |

**Demo acceptance:** trigger a failure → open its incident → inspect real telemetry and code evidence → observe baseline failure → inspect the proposed diff → observe verification results → record a developer decision.

## Technology choices

| Layer | Proposed MVP technology | Role |
| :--- | :--- | :--- |
| Frontend | Next.js · React · Tailwind CSS | Incident dashboard and review experience |
| Backend | Python · FastAPI | Incident APIs and report access |
| Orchestration | LangGraph | Stateful investigation workflow |
| LLM integration | Gemini or OpenAI adapter | Structured hypotheses and patch generation |
| Database | PostgreSQL | Durable state, metadata, and audit records |
| Background work | Redis | Investigation job queue |
| Instrumentation | OpenTelemetry | Distributed trace context and telemetry |
| Observability | Loki · Jaeger | Log retrieval and trace inspection |
| Execution | Docker | Reproducible test environments |
| Repository integration | GitHub | Source revision context and future PR workflow |

Prometheus, Grafana, and pgvector are planned extensions. The first implementation focuses on one known repository and a complete investigation path.

## Repository guide

### Available documentation

| Document | Contents |
| :--- | :--- |
| [System architecture](docs/ARCHITECTURE.md) | Components, agent state, lifecycle, data model, evidence gates, and execution boundaries |
| [API and event contracts](docs/CONTRACTS.md) | Proposed endpoints, incident payloads, reports, internal events, runner inputs, and review semantics |
| [Hackathon MVP plan](docs/MVP.md) | Build sequence, failure fixtures, demo script, and acceptance criteria |

### Planned implementation layout

The frontend directory below is implemented; the remaining services describe the intended code organization.

| Path | Purpose |
| :--- | :--- |
| [`apps/web/`](apps/web/) | Implemented Next.js dashboard with demo mode and backend adapter |
| `services/api/` | FastAPI routes and persistence |
| `services/worker/` | LangGraph nodes and investigation tools |
| `services/demo/{user,order,payment}/` | Instrumented demo services and failure fixtures |
| `packages/contracts/` | Shared schemas and typed API client |
| `infra/` | Local infrastructure and Compose configuration |
| `tests/e2e/` | Incident-to-verification acceptance checks |
| `docs/` | Architecture, contracts, and implementation plan |

## Run the frontend

```bash
npm ci
npm run dev
```

Open `http://localhost:3000`. The UI runs in a clearly labeled demo mode until connected to a backend. Configure the HTTP adapter through **Connections** or `.env.local`; see [frontend integration](docs/FRONTEND_API.md) for the exact payload contract.

## Implementation roadmap

| Milestone | Deliverable | Completion criterion |
| :--- | :--- | :--- |
| **Foundation** | Three demo services and a deterministic failure fixture | Clean and broken behavior can be reproduced |
| **Observability** | Trace propagation, structured logs, and incident intake | One incident links evidence across services |
| **Investigation** | Agent workflow and repository analysis | Findings reference actual telemetry and a pinned commit |
| **Verification** | Isolated runner and patch evaluation | Baseline failure and patched results are recorded |
| **Developer experience** | Dashboard, reports, and review controls | A developer can inspect and decide on the exact diff |
| **Expansion** | Additional fixtures and integrations | New scenarios meet the same evidence requirements |

See the [MVP build plan](docs/MVP.md) for the proposed 24–48-hour schedule.

## Engineering principles

- **Evidence-backed findings:** claims cite actual telemetry, code, or execution artifacts.
- **Explicit uncertainty:** unsupported hypotheses and incomplete runs remain visible.
- **Reproducible execution:** baseline and patched tests share a pinned revision and controlled fixture.
- **Bounded autonomy:** tools, paths, commands, retries, and execution budgets are constrained.
- **Developer authority:** code application and future PR creation require an explicit developer action.
- **Durable progress:** checkpoints and review events preserve the investigation history.

## Contributing

Start with the [architecture](docs/ARCHITECTURE.md) and [MVP acceptance criteria](docs/MVP.md). Contributions should identify the incident workflow they improve, describe the observable behavior, and include relevant validation.

The first implementation priority is the idempotency failure scenario from request to verification report. Keep interface changes aligned with the [proposed contracts](docs/CONTRACTS.md), and update documentation when implementation decisions change.


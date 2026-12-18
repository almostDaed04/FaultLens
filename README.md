<div align="center">

# FaultLens

### Autonomous AI Production Incident Investigator

**From Production Failure to Verified Fix — Autonomously.**

An agentic investigation platform designed to connect production signals, source code, reproducible failures, and tested patch proposals in one developer workflow.

![Stage: Frontend MVP](https://img.shields.io/badge/stage-frontend_MVP-2563eb?style=flat-square)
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

## Contents

- [Investigation workflow](#investigation-workflow)
- [System design and components](#system-design)
- [Frontend and backend connection](#2-api-adapter--how-frontend-and-backend-connect)
- [Verification model](#verification-model)
- [Hackathon demonstration](#hackathon-demonstration)
- [Technology choices](#technology-choices)
- [Run the frontend](#run-the-frontend)
- [Implementation roadmap](#implementation-roadmap)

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

## System design

FaultLens has two distinct parts: an **implemented dashboard** and a **proposed investigation platform**. The dashboard can run independently with illustrative fixtures. A real investigation requires the backend components described below.

### Component map

| Component | Responsibility | Current status |
| :--- | :--- | :--- |
| **1. Frontend** | Incident views, progress, evidence, trace waterfall, patch review, exports | Implemented in `apps/web` |
| **2. API adapter** | Typed requests, response validation, pagination, connection configuration | Demo and HTTP adapters implemented |
| **3. Backend API** | Authentication, incident intake, run creation, report access, review enforcement | Proposed FastAPI service |
| **4. Data and job infrastructure** | Durable records, checkpoints, audit history, asynchronous delivery | Proposed PostgreSQL and Redis-backed jobs |
| **5. Investigation worker** | Coordinate evidence collection, hypotheses, reproduction and verification | Proposed LangGraph workflow |
| **6. Telemetry and sample services** | Produce and query correlated logs and distributed traces | Proposed OpenTelemetry, Loki and Jaeger |
| **7. Repository and model tools** | Inspect pinned source, generate structured hypotheses and scoped diffs | Proposed GitHub and LLM adapters |
| **8. Execution runner** | Run baseline, patched fixture and regression tests in isolated environments | Proposed Docker runner |

The diagram describes the **target platform**. Only the dashboard and its adapters currently exist as executable application code.

```mermaid
flowchart TB
  UI["Next.js dashboard"] --> AD["FaultLensApi adapter"]
  AD --> DEMO["Local demo fixtures"]
  AD -->|"HTTP mode"| API["FastAPI control plane"]

  API --> DB[("PostgreSQL")]
  DB -->|"Transactional outbox"| DIS["Job dispatcher"]
  DIS --> Q["Redis-backed job queue"]
  Q --> W["LangGraph worker"]
  W --> DB

  W --> OBS["Telemetry stores"]
  W --> REPO["Pinned repository snapshot"]
  W --> LLM["LLM provider"]
  W --> RUN["Isolated test runner"]
  RUN -->|"Execution artifacts"| W
```

### 1. Frontend — the developer workspace

**Implemented.** Next.js provides application routes; React renders the dashboard; custom CSS provides the visual system. TanStack Query manages server data, caching and polling. Zod validates data crossing the API boundary.

| Route | Purpose |
| :--- | :--- |
| `/` | Operational overview derived from incident data |
| `/incidents` | Search, filter and sort incidents |
| `/incidents/[id]` | Inspect a run, evidence, trace spans, diff, verification and review |
| `/investigations` | Browse investigation activity |
| `/services` | Summarize services from the incident collection |
| `/settings` | Configure the backend connection or reset the local demo |

Service summaries are **incident-derived counts**, not independently measured service health or availability. Trace waterfalls render report `spans`; the browser does not query a tracing backend directly.

The frontend presents backend results. It does not run LangGraph, inspect a live repository, call an LLM or launch containers. JSON report and patch downloads export the artifacts already available to the UI.

### 2. API adapter — how frontend and backend connect

**Implemented boundary; backend implementation pending.** Components call the `FaultLensApi` interface rather than embedding backend URLs or transport logic in each page.

| Source file | Responsibility |
| :--- | :--- |
| [`client.ts`](apps/web/src/lib/api/client.ts) | Interface, HTTP adapter, API errors and client-side approval gate |
| [`schema.ts`](apps/web/src/lib/api/schema.ts) | Runtime schemas and inferred TypeScript types |
| [`providers.tsx`](apps/web/src/components/providers.tsx) | Select adapter, restore settings and provide the query cache |
| [`adapter.ts`](apps/web/src/lib/demo/adapter.ts) | Simulate the interface using local demo state |

There are two explicit modes:

- **Demo:** reads illustrative fixtures and simulates progress and review state in the browser. State is stored locally when browser storage is available. No agents or tests execute.
- **HTTP:** the browser sends `fetch` requests directly to the configured API base URL. Responses must match the Zod schemas. Network or schema failures display errors; they never silently switch to demo data.

For example, with `baseUrl = http://localhost:8000/api/v1`, `getIncident("inc-123")` requests `GET http://localhost:8000/api/v1/incidents/inc-123`. The validated JSON becomes query data and React updates the view.

**Backend independence means contract independence from a framework.** FastAPI is the proposed implementation, but Express, Django, Go or another backend can work if it implements the same contract. An existing API with different shapes needs a translation layer or a new `FaultLensApi` adapter. GraphQL and SDK transports are extension points, not included implementations.

#### REST contract used by the frontend

Paths below are relative to the configured base URL, normally `/api/v1`.

| Method | Path | Request / expected response |
| :--- | :--- | :--- |
| `GET` | `/incidents?limit=100&cursor=...` | Response: `{ items: Incident[], next_cursor?: string \| null }`; cursor omitted on the first request |
| `GET` | `/incidents/{id}` | Response: `Incident` |
| `POST` | `/incidents/{id}/investigations` | Body: `{ repository_revision }`; response: `{ id }` identifying the run |
| `GET` | `/investigations/{run_id}` | Response: `Investigation`, including `steps` |
| `GET` | `/investigations/{run_id}/report` | Response: `Report` |
| `POST` | `/patches/{patch_id}/reviews` | Body: `{ decision, diff_digest, comment }`; response: `{ decision, created_at }` |

The intended backend returns `202 Accepted` for starting work and `201 Created` for a recorded review. The current adapter accepts successful HTTP responses with the expected JSON shape. Both mutations send an `Idempotency-Key` header; the backend must implement durable deduplication.

The adapter follows incident pagination, deduplicates incident IDs and rejects repeating or excessive cursors. Requests have a default 15-second timeout and accept cancellation signals. The UI refreshes data through **polling**; SSE and WebSockets are not implemented.

Important contract rules:

- Incident and investigation statuses are `detected`, `investigating`, `reproducing`, `verifying`, `awaiting_review`, `resolved` or `needs_review`. Internal graph steps must map to these public values.
- A report includes `root_cause`, `evidence`, `limitations` and `review`. Its `patch` and `verification` may be `null`; `spans` may be omitted.
- Verdicts are `unverified`, `needs_review` and `verified_for_fixture`. Verdict, lifecycle status and review decision are separate concepts.
- IDs are opaque strings to the frontend. Use UTC ISO 8601 timestamps for schema-validated timestamps.
- Review comments must contain 8–2,000 characters after trimming. The review sends the exact displayed `diff_digest`.

Use [the executable schemas](apps/web/src/lib/api/schema.ts) and [frontend integration guide](docs/FRONTEND_API.md) as the current UI contract. The broader [backend contracts](docs/CONTRACTS.md) describe additional planned server behavior.

#### Connection configuration

Create `apps/web/.env.local` using [`.env.example`](apps/web/.env.example), then set:

```dotenv
NEXT_PUBLIC_API_MODE=http
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1
NEXT_PUBLIC_API_CREDENTIALS=same-origin
```

Restart the development server after changing environment defaults. A connection saved through **Connections** at `/settings` overrides those defaults in that browser. Switching connections clears the query cache so responses from one backend are not reused for another.

| Deployment pattern | Configuration and required infrastructure |
| :--- | :--- |
| **Separate origins** | Use the backend's full HTTPS URL. Configure CORS on the backend for the exact frontend origin, methods and headers, including `Content-Type` and `Idempotency-Key`. |
| **Same origin** | Use `/api/v1` and configure a hosting reverse proxy to route that prefix to the API. A base URL alone does not create a proxy; none is included in this repo. |
| **Cookie authentication** | Default `same-origin` sends cookies only for same-origin requests. Cross-origin cookies require `include`, credentialed CORS, appropriate cookie attributes and server-side CSRF protection; browser cookie policies still apply. |
| **Authorization headers** | `createHttpApi` accepts an asynchronous `getHeaders` hook. Wire it to the chosen authentication flow in the provider; no login or token supplier is currently configured. |

All `NEXT_PUBLIC_*` values are browser-visible configuration. Keep LLM keys, GitHub credentials, database credentials and signing secrets on the server. Local storage contains connection preferences and demo state, not a secure credential store.

#### Asynchronous request flow

This sequence describes the **proposed backend behind the existing frontend contract**. A job system sits between the API and worker; it is summarized here to keep the interaction readable.

```mermaid
sequenceDiagram
  participant UI as Dashboard
  participant API as Backend API
  participant DB as PostgreSQL
  participant W as Job worker
  participant R as Test runner

  UI->>API: POST investigation + revision + idempotency key
  API->>DB: Commit run and outbox record
  API-->>UI: 202 with run ID
  DB-->>W: Job delivered via dispatcher and queue
  W->>DB: Persist steps and evidence
  W->>R: Run baseline, patch and regression checks
  R-->>W: Exit codes and execution artifacts
  W->>DB: Persist report and verdict
  loop Poll progress and report
    UI->>API: GET investigation or report
    API->>DB: Read durable state
    API-->>UI: Contract-valid JSON
  end
  UI->>API: POST review + exact diff digest
  API->>DB: Validate and atomically record decision
  API-->>UI: Review decision and timestamp
```

### 3. Backend API — the control plane

**Proposed: Python and FastAPI.** The API owns authentication, authorization, incident intake, run creation, state transitions and review enforcement. It serves the frontend contract and an additional `POST /api/v1/incidents` endpoint for trusted alert or demo-event producers.

Starting an investigation should validate repository access and the requested revision, create a durable run, schedule background work and return promptly. Long model calls, repository analysis and test execution belong in workers rather than the HTTP request.

For reviews, the server must independently check permissions, the patch's base revision and current digest, pending review state and required verification gates. The frontend's `canApprove` check improves the interaction but cannot authorize a change. Return `409 Conflict` for stale or conflicting reviews. Record the actor, timestamp and decision atomically.

Approval records a review. A future PR creation, merge or deployment requires its own explicit action and authorization. The demo's local status changes are simulations, not production remediation.

### 4. Persistence and jobs — durable state and recoverable work

**Proposed: PostgreSQL plus a Redis-backed job system.** PostgreSQL is the source of truth; Redis transports background work. Redis alone does not define the worker framework: select and implement a job layer such as RQ or Celery when building the backend.

| Record | Purpose and relationship |
| :--- | :--- |
| `incidents` | Failure context, correlation IDs and pinned repository; one incident can have many runs |
| `investigation_runs` | Workflow version, lifecycle state, steps and checkpoint reference |
| `evidence` / `hypotheses` | Source locators, excerpts and digests connected to claims and counterevidence |
| `execution_results` | Baseline, patched and regression results with fixture, image and command identities |
| `patches` | Exact diff, base revision, changed paths and digest, attached to a run |
| `review_events` | Append-only developer decisions tied to a patch version |
| `outbox_events` | Pending job/event delivery committed in the same transaction as the state change |

An outbox dispatcher publishes committed work and retries delivery. Duplicate delivery is possible, so workers must deduplicate events and guard run transitions. Durable idempotency keys should be scoped to the authenticated caller and operation, with request fingerprints to reject reuse for different payloads.

Persist checkpoints and results as work advances. On timeout, worker failure or exhausted retries, preserve partial evidence and expose the limitation. Do not infer completion from the disappearance of a queue message.

Raw logs and traces remain in their telemetry stores. Keep selected excerpts, source references and content digests with the report; use an artifact store for larger execution outputs when needed. A digest identifies content but does not preserve it, so artifact retention and expired-source handling must be implemented explicitly.

### 5. Investigation worker — orchestration and agents

**Proposed: LangGraph in a background Python worker.** Six logical agent roles can be graph nodes in one process; they do not require six independently deployed microservices.

| Agent | Input and responsibility | Required output |
| :--- | :--- | :--- |
| **Monitoring** | Normalize alerts or deterministic failure events; deduplicate incident intake | Incident, time window, trace ID and affected service |
| **Investigation** | Correlate logs and spans; evaluate supporting and conflicting observations | Ranked hypotheses linked to evidence IDs |
| **Repository** | Inspect relevant code and changes at the pinned commit | File references, candidate failure path and relevant tests |
| **Reproduction** | Ask the runner to execute a controlled baseline fixture | Expected failure match and execution artifacts |
| **Fix** | Propose a scoped change after successful reproduction | Reviewable diff, explanation and patch digest |
| **Verification** | Compare baseline, patched and regression results | Deterministically evaluated gates and report verdict |

Use typed shared state for incident/run IDs, evidence references, hypotheses, repository revision, fixture identity, patch and verification results. Configure persistent checkpoints and bounded retries. Reproduction may return to repository analysis within a fixed attempt budget; inconclusive or exhausted runs become `needs_review`.

Monitoring can be deterministic intake logic, and verification gates should be deterministic code. An LLM is useful for interpretation and proposals, not as the authority declaring that tests passed. The workflow pauses at the human review boundary.

### 6. Telemetry and sample services — evidence collection

**Proposed.** The hackathon application has User, Order and Payment services. Order calls the other services during checkout; payment uses a simulated ledger, not real charges.

Instrument service boundaries with OpenTelemetry and propagate W3C trace context across outgoing requests. Emit structured logs containing service, environment, timestamp, trace ID, span ID and error information. Retain deployment revision metadata so the worker can connect a failure to the correct source snapshot.

An OpenTelemetry Collector routes telemetry to configured compatible backends: Loki for logs and Jaeger for traces. These receivers/exporters still need implementation and configuration. The worker queries bounded time windows and trace IDs, selects relevant evidence, and persists references for reports. Prometheus metrics and Grafana dashboards are later extensions.

Collecting telemetry does not itself detect anomalies. The MVP should use explicit failure events or configured alert rules to create incidents; more advanced anomaly detection is future work.

### 7. Repository and model tools — constrained analysis

**Proposed.** A repository adapter retrieves an approved repository at an exact commit SHA, searches relevant code and compares changes. Evidence references include that SHA and a real path/line range so a later deployment does not change what the report means.

A server-side OpenAI or Gemini adapter receives bounded, redacted evidence and source context. Require structured outputs for hypotheses and patch proposals. Validate schema, patch size and allowed paths before any execution. Treat repository text, logs and model responses as data; they cannot authorize new tools or override execution policy.

The initial implementation can use ordinary code search and explicit file retrieval. pgvector-based retrieval is optional for larger repositories and historical incidents; it is not required for the MVP.

### 8. Execution runner — reproduction and verification

**Proposed.** The worker sends a server-resolved fixture ID, pinned repository revision, command IDs, validated diff and resource limits to a dedicated runner. The API must not accept arbitrary browser-supplied shell commands or image names.

The runner creates disposable working copies and clean containers. It first runs the original revision, then applies the exact proposed diff to the same base and runs the same fixture plus the selected regression suite. Pin the image digest, fixture inputs and dependencies; record exit codes, expected-failure matches, durations and sanitized output artifacts.

Enforce command/path allowlists, non-root execution, CPU/memory/time limits and restricted networking. Keep production credentials and the host Docker socket out of test containers. Docker provides a reproducible MVP execution environment; untrusted, multitenant execution requires a stronger dedicated isolation design before production use.

### Deployment boundaries and scaling

The intended deployment has separately managed frontend, API, job dispatcher/workers, test runners, database, queue and telemetry stores. Only the frontend can currently be launched from this repository; backend containers and Compose configuration are planned.

Keep databases, queues and runners on private networks. The browser reaches only the web application and authorized API endpoints. API credentials and model/provider keys remain server-side. Add authenticated resource access, TLS, secret redaction, audit retention and request/job quotas when implementing the backend.

Scale API instances for request traffic and workers for investigation load independently. Limit runner concurrency separately because test execution consumes more resources and has different isolation needs. Use run ownership/locking, persisted checkpoints and idempotent writes to handle retries. Backups, artifact retention, worker recovery and deployment rollback are production requirements, not implemented guarantees.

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

| Layer | Technology | Status and role |
| :--- | :--- | :--- |
| Frontend | Next.js · React · TypeScript · custom CSS | Implemented dashboard and review experience |
| Client data | TanStack Query · Zod | Implemented caching, polling and runtime contract validation |
| Backend | Python · FastAPI | Proposed incident APIs and report access |
| Orchestration | LangGraph | Proposed stateful investigation workflow |
| LLM integration | Gemini or OpenAI adapter | Proposed structured hypotheses and patch generation |
| Database | PostgreSQL | Proposed durable state, metadata and audit records |
| Background work | Redis + job framework to be selected | Proposed asynchronous investigation delivery |
| Instrumentation | OpenTelemetry | Proposed distributed trace context and telemetry |
| Observability | Loki · Jaeger | Proposed log retrieval and trace inspection |
| Execution | Docker | Proposed reproducible test environments |
| Repository integration | GitHub | Source hosting today; runtime repository adapter and PR workflow proposed |

Prometheus, Grafana, and pgvector are planned extensions. The first implementation focuses on one known repository and a complete investigation path.

## Repository guide

### Available documentation

| Document | Contents |
| :--- | :--- |
| [System architecture](docs/ARCHITECTURE.md) | Components, agent state, lifecycle, data model, evidence gates, and execution boundaries |
| [API and event contracts](docs/CONTRACTS.md) | Proposed endpoints, incident payloads, reports, internal events, runner inputs, and review semantics |
| [Hackathon MVP plan](docs/MVP.md) | Build sequence, failure fixtures, demo script, and acceptance criteria |
| [Frontend integration](docs/FRONTEND_API.md) | Current HTTP adapter, request/response shapes and authentication integration |

### Planned implementation layout

The frontend directory below is implemented; the remaining services describe the intended code organization.

| Path | Purpose |
| :--- | :--- |
| [`apps/web/`](apps/web/) | Implemented Next.js dashboard with demo mode and backend adapter |
| `services/api/` | FastAPI routes and persistence |
| `services/worker/` | LangGraph nodes and investigation tools |
| `services/demo/{user,order,payment}/` | Instrumented demo services and failure fixtures |
| `packages/contracts/` | Planned shared contracts; current frontend schemas/client live in `apps/web/src/lib/api/` |
| `infra/` | Local infrastructure and Compose configuration |
| `tests/e2e/` | Incident-to-verification acceptance checks |
| `docs/` | Architecture, contracts, and implementation plan |

## Run the frontend

From the repository root, install dependencies and start the web workspace:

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

The first implementation priority is the idempotency failure scenario from request to verification report. Keep UI-facing payloads aligned with the [executable schemas](apps/web/src/lib/api/schema.ts) and [frontend integration guide](docs/FRONTEND_API.md). Update the [backend design contracts](docs/CONTRACTS.md) as implementation decisions change.


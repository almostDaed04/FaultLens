<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/faultlens-logo-dark.png">
    <img src="docs/faultlens-logo.png" width="258" alt="FaultLens">
  </picture>
</h1>

### Autonomous AI Production Incident Investigator

**From Production Failure to Verified Fix — Autonomously.**

Trigger a checkout failure, trace it across three services and inspect the tested fix before recording a review.

![Stage: Full-stack MVP](https://img.shields.io/badge/stage-full_stack_MVP-2563eb?style=flat-square)
![Focus: Agentic AI](https://img.shields.io/badge/focus-agentic_AI-7c3aed?style=flat-square)
![Domain: Developer Tools](https://img.shields.io/badge/domain-developer_tools-0891b2?style=flat-square)
![Approach: Evidence First](https://img.shields.io/badge/approach-evidence_first-059669?style=flat-square)

[Quick start](#quick-start) · [Architecture](docs/ARCHITECTURE.md) · [API Reference](docs/CONTRACTS.md) · [Demo Guide](docs/MVP.md) · [Frontend integration](docs/FRONTEND_API.md)

**[▶ Watch the 2-minute demo](https://raw.githubusercontent.com/arpitkjaiswal/FaultLens/main/docs/faultlens-tour.mp4)** · English narration and captions · [MP4 file](docs/faultlens-tour.mp4)

[![Watch FaultLens investigate a duplicate charge, verify the patch and record a developer review](docs/faultlens.webp)](https://raw.githubusercontent.com/arpitkjaiswal/FaultLens/main/docs/faultlens-tour.mp4)

</div>

---

## Quick start

FaultLens is a **runnable local hackathon MVP**. Next.js connects directly to FastAPI. A LangGraph worker investigates checkout failures using captured logs, measured HTTP spans, a temporary Git repository and executable tests. The default setup works without Docker, cloud accounts or model credentials.

Use Python 3.12, Node.js 22.12+ with npm, and Git. From the repository root on macOS or Linux, run

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r services/requirements.txt
npm ci
npm run dev
```

On Windows, create the environment with `py -3.12 -m venv .venv` and use `.venv\Scripts\python.exe` for the pip command. The launcher starts both servers on loopback.

Open **[FaultLens](http://127.0.0.1:3000)** and select **Open workspace**. In **Checkout lab**, choose **Duplicate charge** and click **Trigger failure**. To skip the introduction, bookmark the [workspace](http://127.0.0.1:3000/#workspace). The dashboard opens the new incident automatically. Inspect **Evidence**, **Trace waterfall** and **Patch & verification**, then approve or reject the exact diff.

If a previous session saved a demo connection, open **Connections** and select **HTTP** with `http://127.0.0.1:8000/api/v1`. [API health](http://127.0.0.1:8000/api/v1/health) and [interactive API docs](http://127.0.0.1:8000/docs) are available while the backend is running.

> [!NOTE]
> This single-user lab exercises deliberately injected failures in bundled services. It does not connect to production systems or process real payments. Local repair rules work offline. [Optional model assistance](#model-assistance) is constrained to the fixture changes and labeled in the report.

## Demo scenarios

| Scenario | Observable failure | Verified repair |
| --- | --- | --- |
| Duplicate charge | A retry creates a second ledger entry. Order detects it and returns HTTP 409. | Reuse the original idempotency key. |
| Payment timeout | A 20 ms client deadline expires during a 120 ms payment. Order returns HTTP 504. | Restore the one-second fixture timeout. |
| Schema mismatch | Payment returns `payment_id` when Order expects `charge_id`. Checkout returns HTTP 500. | Restore the contracted response field. |

Each trigger creates an independent incident. Leave **Investigate automatically** selected for the complete workflow, or clear it to demonstrate a manual start. See the [presentation walkthrough](docs/MVP.md).

## System design

```mermaid
flowchart TD
  UI["Next.js dashboard"] --> AD["Typed API adapter"]
  AD -->|"HTTP mode"| API["FastAPI"]
  AD -->|"Demo mode"| FIX["Browser fixtures"]
  API -->|"Trigger checkout"| LAB["Order, User and Payment"]
  LAB -->|"Logs and trace"| DB[("SQLite workspace")]
  API -->|"Queries and decisions"| DB
  DB -->|"Pending run"| W["LangGraph worker"]
  W --> GIT["Pinned lab Git repository"]
  W --> AI["Optional model"]
  W --> R["Local or Docker runner"]
  R -->|"Test outcomes"| W
  W -->|"Progress and report"| DB
```

### 1. Frontend

The [Next.js workspace](apps/web/) uses React, TypeScript, TanStack Query, Zod and custom CSS. The overview and incident list summarize API data. Incident detail shows the live timeline, root cause, logs, trace waterfall, diff, verification gates and review form. Service counts come from the incident collection. Use **Export** for a JSON report or **Patch** for the unified diff.

### 2. How frontend and backend connect

[Providers](apps/web/src/components/providers.tsx) select a [typed adapter](apps/web/src/lib/api/client.ts). In HTTP mode the browser calls the configurevd API directly, validates the JSON with [Zod schemas](apps/web/src/lib/api/schema.ts) and updates the React Query cache. The incident page polls progress and fetches the report once the run leaves its active states. Failed HTTP requests surface an error. Switching connections clears cached data.

The default URL is `http://127.0.0.1:8000/api/v1`. The dashboard discovers **Checkout lab** through `GET /health`. External backends can omit this extension and implement the six core operations below. For a different payload shape or protocol, implement the `FaultLensApi` interface in a separate adapter. [Connection settings and CORS](docs/FRONTEND_API.md) are documented separately.

```mermaid
sequenceDiagram
  participant UI as Browser
  participant API as FastAPI
  participant DB as SQLite
  participant W as Worker
  participant R as Runner
  UI->>API: Trigger checkout with a scenario
  API->>R: Run broken checkout
  R-->>API: HTTP result, logs and spans
  API->>DB: Store incident and optional run
  API-->>UI: 201 with incident and latest run ID
  opt Manual start
    UI->>API: Start investigation at pinned revision
    API->>DB: Insert pending run
    API-->>UI: 202 with run ID
  end
  par Investigate
    W->>DB: Read pending run and captured evidence
    W->>R: Reproduce, apply diff and run tests
    R-->>W: Exit codes, outputs and timings
    W->>DB: Persist steps, evidence and verdict
  and Track progress
    UI->>API: Poll incident and run
    API-->>UI: Current state and steps
  end
  UI->>API: Fetch report after completion
  API-->>UI: Evidence, patch and test gates
  UI->>API: Review patch ID and digest
  API->>DB: Check current version and record review
  API-->>UI: Decision and timestamp
```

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

The API returns `202 Accepted` for starting work and `201 Created` for a recorded review. The current adapter accepts successful HTTP responses with the expected JSON shape. Both mutations send an `Idempotency-Key` header; SQLite stores the response and request fingerprint for each key. Replaying a matching request returns its original result.

The adapter follows incident pagination, deduplicates incident IDs and rejects repeating or excessive cursors. Requests have a default 15-second timeout and accept cancellation signals. The UI refreshes data through **polling**; SSE and WebSockets are not implemented.

Important contract rules:

- Incident and investigation statuses are `detected`, `investigating`, `reproducing`, `verifying`, `awaiting_review`, `resolved` or `needs_review`. Internal graph steps must map to these public values.
- A report includes `root_cause`, `evidence`, `limitations` and `review`. Its `patch` and `verification` may be `null`; `spans` may be omitted.
- Verdicts are `unverified`, `needs_review` and `verified_for_fixture`. Verdict, lifecycle status and review decision are separate concepts.
- IDs are opaque strings to the frontend. Use UTC ISO 8601 timestamps for schema-validated timestamps.
- Review comments must contain 8–2,000 characters after trimming. The review sends the exact displayed `diff_digest`.

Use [the executable schemas](apps/web/src/lib/api/schema.ts) and [frontend integration guide](docs/FRONTEND_API.md) as the current UI contract. See the [API reference](docs/CONTRACTS.md) for the checkout endpoint and example calls.

### 3. Backend API

[FastAPI](services/api/main.py) accepts a scenario name, captures a failed checkout and queues a run by default. The server owns all paths, commands and image choices. The local API accepts loopback clients and the configured local origins. There are no user accounts or tenant boundaries. Keep this workspace local.

### 4. Storage and background jobs

[SQLite](services/api/store.py) stores incidents, captured observations, runs, reports, review events and idempotency records in `.faultlens/workspace.sqlite3`. Set `FAULTLENS_DB` to choose a separate workspace. The API writes the run and incident pointer atomically. A single background thread processes unfinished runs and rescans on startup. Interrupted investigations rerun from the beginning. Run one API process per database.

### 5. Agent workflow

The [LangGraph workflow](services/api/workflow.py) persists progress after each step. These seven nodes run in a single worker (with a bounded retry edge from Reproduction back to Repository on transient mismatch).

| Node | Action | Evidence or output |
| --- | --- | --- |
| Monitoring | Check the captured HTTP failure or alert signature | Status, signature and trace ID |
| Investigation | Correlate service logs and spans (local DB, Loki, Jaeger) | Linked entries across services |
| Hypothesis | Rank evidence-backed root-cause claims (LLM or local rule) | Ranked `hypotheses` rows with confidence |
| Repository | Inspect the deployment diff at the pinned SHA | Revision check and Git diff |
| Reproduction | Execute the broken checkout in a clean directory (1 bounded retry) | Nonzero exit and matching failure |
| Fix | Propose the allowed repair and compute a unified diff | Patch ID, SHA-256 digest and explanation |
| Verification | Apply that exact diff and execute the fixture and regression suite | Recorded gates and a bounded verdict |

### 6. Services and telemetry

[Order](services/demo/order.py) calls [User](services/demo/user.py) and [Payment](services/demo/payment.py) through three ephemeral loopback HTTP servers inside a disposable Python process. The [harness](services/demo/exercise.py) propagates trace context, measures spans and captures structured logs. No external telemetry infrastructure is needed.

### 7. Source analysis and model assistance

The [checkout lab](services/api/lab.py) builds a small two-commit repository from the bundled healthy sources and one injected change. The reported base SHA belongs to this fixture repository. FaultLens recreates it for reproduction and verifies the SHA. Downloaded patches target that broken fixture. The application repository stays untouched.

#### Model assistance

The default rule restores the known line in the deployed diff. To enable an optional OpenAI-compatible chat completions endpoint, set `FAULTLENS_MODEL_KEY` and `FAULTLENS_MODEL` in the server environment before launch. Override `FAULTLENS_MODEL_URL` to supply a full endpoint URL. The provider receives the lab deployment diff and synthetic checkout logs. The worker accepts only a structured suggestion matching the permitted repair. An unavailable or invalid response falls back to the local rule. The report identifies the path used.

### 8. Test runner and verification

The local runner launches isolated-mode Python processes in disposable directories for trusted fixture code. For Docker mode, start a local daemon and run

```bash
docker pull python:3.12-slim
FAULTLENS_RUNNER=docker npm run dev
```

The Docker runner resolves the local image ID at startup and uses it for each check. Containers run as a non-root user with read-only source, no external networking and bounded resources. The local runner reports its Python version in the execution identity field.

## Verification model

A proposed change earns `verified_for_fixture` only after the baseline fails with the expected signature, the exact patch applies to the pinned revision, the same checkout succeeds and all five regression checks pass. The suite covers normal checkout, retry, delayed payment, response schema and a denied user.

The backend checks the latest run, pending decision, base revision, patch digest and test results before accepting approval. Failed or incomplete runs remain visible as `needs_review`. A rejection keeps the incident open. Approval closes the lab incident and records a decision. It does not merge, deploy or change a production service.

## Development and testing

| Task | Command |
| --- | --- |
| Full local workspace | `npm run dev` |
| Browser-only illustrative demo | `npm run dev:demo` |
| Frontend with a separately managed backend | `npm run dev:web` |
| API only | `.venv/bin/python -m uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers` |
| Backend integration tests | `.venv/bin/python -m unittest discover -s services/tests -v` |
| Frontend checks | `npm test`, `npm run lint`, `npm run typecheck`, `npm run build` |
| Browser tests | Run `npx playwright install chromium` once, then `npm run test:e2e` with ports 3000 and 8000 free. |

## Production stack

In addition to the zero-infra local SQLite workspace (`npm run dev`), the repository includes a full distributed stack via [`docker-compose.yml`](docker-compose.yml):

- **Storage & Queue**: PostgreSQL (`services/migrations/001_initial_postgres.sql`) with a transactional outbox + Redis job queue and standalone `dispatcher` / `worker` processes (`python -m services.api.worker`).
- **Auth & Security**: Opt-in `FAULTLENS_AUTH_MODE=required` with HS256 JWTs (`POST /auth/logout` revocation), revocable `X-API-Key` credentials, tenant isolation, RBAC (`viewer` / `reviewer` / `admin`), secret redaction, and sliding-window rate limiting.
- **Telemetry & Integrations**: OTLP/JSON log & trace ingestion, Loki & Jaeger HTTP connectors, Prometheus `/metrics`, SSE incident streams, GitHub webhook HMAC verification with tenant routing, and allowlisted Git repository inspection.
- Copy [`.env.example`](.env.example) and run `docker compose up --build`.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/CONTRACTS.md`](docs/CONTRACTS.md) for details. Future roadmap items (GitHub PR automation, Grafana dashboards, pgvector retrieval, multi-language runners) remain separate extensions.

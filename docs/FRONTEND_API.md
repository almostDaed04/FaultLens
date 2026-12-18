# Frontend integration

Follow the [full-stack quick start](../README.md#quick-start). The default setup connects the browser directly to FastAPI on `http://127.0.0.1:8000/api/v1`. A saved browser connection takes precedence over environment defaults. Switch modes through **Connections**. For a frontend-only demo, run `npm run dev:demo` with a fresh browser profile. Demo mode simulates investigations locally.

The bundled API uses the loopback interface and accepts the dashboard at `http://127.0.0.1:3000` or `http://localhost:3000`. The HTTP adapter probes `GET /health` to discover lab support. A response containing `checkout_lab: true`, `runner` set to `local` or `docker`, and a boolean `model_configured` enables [checkout triggers](CONTRACTS.md#run-a-checkout). Other backends can omit this capability.

## External backends

To connect a backend, use the **Connections** page or set `NEXT_PUBLIC_API_MODE=http` and `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000/api/v1` in `apps/web/.env.local` (copy `.env.example`). For a cross-origin cookie session choose `NEXT_PUBLIC_API_CREDENTIALS=include`; configure exact-origin CORS with credentials and server-side CSRF protection. Never put API keys in `NEXT_PUBLIC_` variables or browser local storage. The browser sends requests directly to the configured API. HTTP failures never fall back to demo fixtures.

The UI depends on `FaultLensApi` in `apps/web/src/lib/api/client.ts`. Swap that adapter to integrate a different transport. All responses are validated against Zod schemas in `schema.ts`, and the HTTP adapter accepts a configurable auth header supplier. Keep authorization and verification decisions on the server.

## REST payloads

The HTTP adapter expects a versioned base URL and these paths:

| Method | Relative path | Expected response |
| --- | --- | --- |
| GET | `/incidents?limit=100&cursor=...` | `{ "items": Incident[], "next_cursor": string \| null }` |
| GET | `/incidents/{id}` | `Incident` |
| GET | `/investigations/{run_id}` | `Investigation` |
| GET | `/investigations/{run_id}/report` | `Report` |
| POST | `/incidents/{id}/investigations` | `{ "id": "run-id" }` (202); body `{ "repository_revision": "sha" }` |
| POST | `/patches/{id}/reviews` | `{ "decision": "approve", "created_at": "ISO timestamp" }` (201); body `{ "decision", "diff_digest", "comment" }` |

Mutations carry an `Idempotency-Key` header. Stale review versions must return HTTP 409. Valid schemas and sample fields are in `apps/web/src/lib/api/schema.ts` and `docs/CONTRACTS.md`. The UI displays all failed or missing verification gates and allows approval only for `verified_for_fixture`, but the server must independently enforce exact patch digest, base revision, permission, and test gates. Approval records a review; it does not merge or deploy. Return JSON error status codes, enforce per-tenant resource access, and redact secrets from excerpts. Optional report `spans` enables the trace waterfall. All timestamps are UTC ISO 8601.

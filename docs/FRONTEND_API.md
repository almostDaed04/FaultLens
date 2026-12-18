# Frontend integration

The working dashboard lives in `apps/web`. Run `npm ci && npm run dev` at repository root, then open `http://localhost:3000`. It defaults to an explicitly labeled local demo. No actual agents, log ingestion, test containers, patches, or deployments are executed in demo mode.

To connect a backend, use the **Connections** page or set `NEXT_PUBLIC_API_MODE=http` and `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1` in `apps/web/.env.local` (copy `.env.example`). For a cross-origin cookie session choose `NEXT_PUBLIC_API_CREDENTIALS=include`; configure exact-origin CORS with credentials and server-side CSRF protection. Never put API keys in `NEXT_PUBLIC_` variables or browser local storage. The browser sends requests directly to the configured API. HTTP failures never fall back to demo fixtures.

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

The demo fixtures illustrate the experience for the presentation. Show a real, backend-produced report before claiming an end-to-end investigation works.

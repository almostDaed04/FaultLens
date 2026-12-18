# FaultLens frontend

A Next.js 16, React 19 and TypeScript incident investigation workspace with a dark operations dashboard, searchable incidents, evidence and trace views, patch diffs, verification gates, review controls and a demo mode. It is stored under `apps/web` in the main FaultLens repository.

From the repository root:

```bash
npm ci
npm run dev
```

Open http://localhost:3000. The demo mode uses labeled illustrative fixtures and stores simulated reviews in the browser. Connect a real backend from **Connections**, or copy `.env.example` to `.env.local` and set `NEXT_PUBLIC_API_MODE=http` and `NEXT_PUBLIC_API_BASE_URL`. See [the integration guide](../../docs/FRONTEND_API.md) for exact payloads and backend responsibilities.

Run `npm run lint`, `npm run typecheck`, `npm run test`, and `npm run build` before release. No actual production investigation occurs until a compatible backend is connected.

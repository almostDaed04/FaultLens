# FaultLens dashboard

Follow the [repository setup](../../README.md#quick-start) to run Next.js and FastAPI together. The default HTTP adapter connects to `http://127.0.0.1:8000/api/v1`.

For another backend, run `npm run dev:web` at the repository root and configure **Connections**. Use `npm run dev:demo` for browser-only illustrative data. Saved browser settings override these defaults. See [frontend integration](../../docs/FRONTEND_API.md).

Run `npm run lint`, `npm run typecheck`, `npm test` and `npm run build` from the repository root. With the backend dependencies installed, run `npx playwright install chromium` and `npm run test:e2e` to exercise all three checkout scenarios in Chromium.

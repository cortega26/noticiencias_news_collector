# Plan 269 — Proxy `/readyz` and `/healthz` in Admin Dev Server

- **Status:** DONE
- **Priority:** P1
- **Effort:** S
- **Depends on:** 204, 268

## Problem

`BackendConnection.astro` polls `GET /readyz` on the Astro dev origin (`http://127.0.0.1:4321/readyz`), while `apps/admin/astro.config.mjs` only proxied `/v1` to `ADMIN_API_TARGET` (`http://localhost:8000`). Requests to `/readyz` hit Astro's static router and returned HTTP 404 HTML, causing the sidebar status card to report *"La API respondió con un error"* even when the API at `:8000/readyz` returned `200 OK {"status":"ready"}`.

## Implementation

- [x] Proxy `/readyz` and `/healthz` alongside `/v1` in `apps/admin/astro.config.mjs` using a shared `apiProxy` config.
- [x] Add regression test `apps/admin/src/lib/devProxy.test.ts` asserting `/v1`, `/readyz`, and `/healthz` are proxied.
- [x] Verify `npm run lint`, `npm test`, `npm run check`, `npm run build` in `apps/admin`, plus `validate_plans_ledger.py` and `inventory-check`.
- [x] Merge PR, deploy via `deploy_runtime.py --apply`, and verify `GET http://127.0.0.1:4321/readyz` returns `200 OK {"status":"ready"}`.

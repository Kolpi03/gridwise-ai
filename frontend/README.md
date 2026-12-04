# GRIDWISE AI – frontend

Next.js 16 (App Router) single-page client for the GRIDWISE AI API. All data shown is **simulated** (see the root README).

## Run locally
```bash
npm ci
echo NEXT_PUBLIC_API_URL=http://localhost:8000 > .env.local   # the FastAPI backend
npm run dev                                                   # http://localhost:3000
```
`NEXT_PUBLIC_API_URL` is inlined at **build** time, so set it before `npm run build` (production builds have no localhost
fallback and show a clear error if it is missing). Optional, local demos only: `NEXT_PUBLIC_DEMO_MODE=true` and
`NEXT_PUBLIC_DEMO_PASSWORD=...` show one-click demo-account buttons on the login page; anything in `NEXT_PUBLIC_*` is
public, so never use them for a real deployment.

## Structure
| Path | Purpose |
|---|---|
| `app/page.tsx`, `app/login/` | landing page, login (React Hook Form + Zod) |
| `app/(app)/*` | authenticated pages (dashboard, map, zone dashboards, forecast, anomalies, cooling, renewable, optimisation, recommendations, sustainability, reports, IoT, models, users, settings) |
| `components/AppShell.tsx` | navigation, role-filtered menu, client-side redirect to `/login` when no session |
| `components/ui` | hand-written UI primitives (`Card`, `Kpi`, `Table`, `Q` = loading/error/data wrapper for TanStack Query) |
| `components/charts`, `components/maps` | Recharts wrappers; Leaflet map (loaded client-side only) |
| `lib/api.ts` | `fetch` wrapper: bearer token, error messages, 401 → sign-out, CSV download |
| `e2e/` | Playwright specs (`smoke.spec.ts` local stack; `production.spec.ts` runs only when `E2E_BASE_URL` and `E2E_API_URL` are set) |

Authentication: the JWT is kept in `localStorage` and sent as a bearer token; authorisation is enforced by the API (the UI
only hides what a role cannot use). See `docs/security_report.md` for the trade-offs.

## Checks
```bash
npx tsc --noEmit && npm run lint && npm run build
npx playwright install chromium
npx playwright test e2e/smoke.spec.ts      # needs API on :8000 (seeded demo DB) and the web app on :3000
```
`e2e/screenshots.spec.ts` regenerates `../demo/screenshots/*.png` (overwrites them); run it deliberately.

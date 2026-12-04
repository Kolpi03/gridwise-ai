# Architecture

```
 simulator / ESP32 design ──MQTT──► Mosquitto ──► iot/mqtt/worker.py ──┐
 simulator (source=simulated) ──HTTP POST /api/iot/ingest ────────────┤  backend/app/iot/ingest.py:
                                                                       │  validate · HMAC device auth · de-duplicate · quality flags
                                                                       ▼
 Next.js SPA ──REST + JWT──► FastAPI (backend/app/main.py)
                                ├─ middleware: per-user GET response cache (core/cache.py), CORS
                                ├─ api/: auth, campus, energy, intel (forecast/anomaly/cooling/renewable/optimisation/recommendations), ops (reports/IoT/admin)
                                ├─ services/: analytics (cached hourly pandas frame), forecast, anomaly, cooling, optimisation, recommendation, seed
                                ├─ ml/: model bundles loaded via ml/serialization.py; exogenous inputs via ml/forecasting/exogenous.py
                                └─ optimization/: OR-Tools GLOP load shifting, SciPy HiGHS cooling LP, renewable dispatch
                                        │
                                  SQLAlchemy 2 ──► PostgreSQL 16 (production) / SQLite (local dev, tests)
 Celery beat + worker (Redis): hourly forecast and anomaly→recommendation jobs (inference only)
 Offline: scripts/generate_data.py → scripts/train_models.py → ml/models + ml/reports → scripts/evaluate_models.py (verification)
```

* **Frontend** (`frontend/`): Next.js App Router, TypeScript, Tailwind, Recharts, TanStack Query, React Hook Form + Zod,
  Leaflet. Pages are client components that call the API through `lib/api.ts`; shadcn-style primitives are hand-written in `components/ui`.
* **Backend** (`backend/app`): `api/` routers (thin), `services/` (business logic), `models/tables.py` (19 tables),
  `core/` (settings, DB engine, JWT/bcrypt, dependencies for RBAC/zone scope), `iot/ingest.py`, `bootstrap.py` (production start-up).
* **Request flow example (24 h forecast page):** `GET /api/forecast?scope=campus&horizon=24_hours` → `current_user` decodes
  the JWT → role/zone checks → reads precomputed rows from `forecasts` → joins the last 72 h of actuals from the cached analytics frame → JSON.
  Forecast rows are produced by `forecast_service.run_forecast` (seed, `POST /api/forecast/run`, or the hourly Celery job).
* **Campus clock:** the dataset is historical, so "now" is the **median of each meter's latest reading** (`services/common.data_now`),
  not the wall clock or the single newest reading.
* **Safety:** monitoring and recommendation only. No endpoint writes to equipment; optimisation runs are `mode="recommendation"` and need approval.
* **Roles:** `super_admin`, `energy_manager`, `zone_manager` (one assigned zone), `viewer` (no building-level residential data).
  JWT bearer tokens (8 h, HS256), bcrypt hashes, admin-only registration, login throttling, audit log for writes/logins.
* **Time:** stored as naive UTC, presented in IST (Asia/Kolkata, UTC+5:30); all hour-of-day features use local time.

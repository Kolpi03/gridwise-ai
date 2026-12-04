# Project audit

Date: 2026-12-04 · Commit audited: `e28f358` (single "Initial project setup" commit) · Auditor: Claude Code, at the maintainer's request.
Environment: Windows 11, Python 3.13.18 (pinned dependencies), Node 24 / npm 11, Docker 29. Companion documents:
[`ml_audit.md`](ml_audit.md), [`testing_report.md`](testing_report.md), [`security_report.md`](security_report.md).

## 1. What the system is
A monorepo with five parts that talk through the database and the REST API:

| Part | Path | Role |
|---|---|---|
| Frontend | `frontend/` | Next.js 16 client; calls the API with a bearer JWT (`lib/api.ts`) |
| API | `backend/app/` | FastAPI routers → services → SQLAlchemy; RBAC in `core/deps.py`; per-user GET cache middleware |
| ML | `ml/`, `scripts/` | simulated data generator, offline training, saved bundles, anomaly detector (also used online) |
| Optimisation | `optimization/` | OR-Tools load-shifting LP, SciPy cooling LP, solar dispatch accounting |
| IoT | `iot/`, `backend/app/iot/` | MQTT subscriber + simulator; shared ingestion/validation function |
| Ops | `backend/Dockerfile`, `docker-compose.yml`, `render.yaml`, `.github/workflows/ci.yml`, `backend/alembic/` | container, local stack, hosting example, CI, migrations |

The database is the integration point: seeding/ingestion write readings; services read a cached hourly pandas frame; ML
inference writes `forecasts`/`anomalies`; recommendations are generated from anomalies, cooling analysis, optimisation runs and forecasts.

## 2. Baseline state (before any change)
* `ruff check` – pass. `validate_data.py` – VALID.
* `pytest` – **19 passed, 4 failed, 29 errors** (Windows). `tsc` – pass. ESLint – 0 errors, 7 warnings. `next build` – pass.

## 3. Findings and fixes
Severity: Critical = feature broken; High = wrong results / exploitable; Medium = robustness/correctness; Low = quality.

### 3.1 Broken or incomplete functionality
| Sev. | Finding | Files | Fix |
|---|---|---|---|
| Critical | XGBoost model bundles could not be loaded outside the OS/C++ runtime they were pickled on (RNG-state text format); all forecasting broke on Windows. | `ml/models/*.joblib`, `ml/forecasting/train.py`, `ml/renewable/solar.py`, `forecast_service.py` | New `ml/serialization.py` (portable UBJSON for XGBoost); artifacts converted losslessly; verified on Windows + Linux. Details: `ml_audit.md` §2 |
| High | A single reading stamped with the wall clock (IoT simulator, test ingestion) moved the campus "now" to today: 14-day windows emptied (cooling returned nothing) and `/api/renewable/overview` returned **500** (`predict` on 0 rows). It also made tests order-dependent and would break as time passes. | `services/common.py`, `api/intel.py` | `data_now` = median of per-meter latest readings; solar backtest returns an empty series when there is no weather. Test added. |
| High | Serving-time occupancy ignored day type, making the 24 h forecast worse than the baseline in operation. | `forecast_service.py` | Shared `ml/forecasting/exogenous.py` (day-type-aware profile). `ml_audit.md` §4 |
| Medium | Unreachable PostgreSQL made start-up/health checks hang for minutes (no connect timeout). | `core/db.py` | `DB_CONNECT_TIMEOUT` (default 10 s) |
| Medium | MQTT worker died on any database exception and did not retry its first broker connection. | `iot/mqtt/worker.py` | try/except per message, `reconnect_delay_set`, `retry_first_connection` |
| Medium | `docker-compose.yml` did not pass `SEED_DEMO_DATA` / `SEED_DEMO_USERS`, so the documented demo seeding could not be enabled. | `docker-compose.yml` | pass-through with `false` defaults |
| Medium | Cooling *analysis* hard-coded a 25 % setback while the cooling *optimiser* used the `setback_min_fraction` setting. | `cooling_service.py` | both use the setting |
| Low | `zone_dashboard` 500 if the zone row is missing; recommendation sort `KeyError` on unknown priority. | `api/energy.py`, `api/intel.py` | guarded |

### 3.2 Duplicate or unnecessary code
* `backend/app/services/seed.py::device_key` duplicates `iot/ingest.py::device_key` (unused) – left in place, noted.
* `scripts/evaluate_models.py` duplicated nothing useful (it only printed JSON) – replaced by a real verification script; anomaly rule/metric code is now shared via `detect.rules()` / `detect.confusion()`.
* Unused frontend imports (4) and default create-next-app SVGs in `frontend/public/` (unused, harmless) – imports removed.
* `backend/app/{ml,optimization,repositories,schemas}/__init__.py` are empty placeholder packages – harmless, noted.

### 3.3 Imports and dependencies
* `requirements.txt` and `backend/requirements.txt` are identical copies (Docker uses the latter) – keep them in sync or make one include the other.
* Pinned NumPy 2.5.4 requires Python ≥ 3.12; README previously implied any Python 3 – documented.
* Test-only tools (`pytest`, `ruff`, `httpx`) and `matplotlib` (unused at runtime) are installed into the production image – split into `requirements-dev.txt` (recommendation).
* `python-jose` is lightly maintained – PyJWT recommended (`security_report.md`).
* pandas 3.1 emits `Pandas4Warning` for `.dt.dayofweek` (used in several ML files) – suppressed in `pytest.ini`; migrate to `.dt.day_of_week` before pandas 4.

### 3.4 Error handling
* Fixed: unbounded `days` query parameters on cooling/renewable endpoints (`ge/le` added), DB connect timeout, MQTT worker resilience, empty-window solar backtest.
* Fine as is: IoT ingestion never raises on bad data; bootstrap masks passwords; global FastAPI error format is `{"detail": ...}` everywhere.

### 3.5 Security (full list in `security_report.md`)
Fixed: production start with a default/short `SECRET_KEY`; hard-coded CORS wildcard for `gridwise-ai*.vercel.app`; unauthenticated
cache-invalidation amplification on `/api/iot/ingest`; no login throttling; user-enumeration timing; missing validation on
user role/zone, building coordinates and operating hours; container ran as root; dev services exposed on all interfaces; E2E
suite defaulting to a third-party deployment.

### 3.6 API integrations
* Frontend ↔ API: every page uses the documented endpoints (verified by the Playwright smoke run against a live local stack).
* E2E `production.spec.ts` and `record-demo.mjs` targeted the original author's Vercel/Render URLs by default – now opt-in via env vars.

### 3.7 Environment variables
* `.env.example` listed three unused variables (`JWT_SECRET_KEY`, `WEATHER_API_KEY`, `OPENAI_API_KEY`) and omitted used ones (`ENVIRONMENT`, `EXTRA_CORS_ORIGINS`, admin bootstrap) – rewritten, including the new `CORS_ORIGIN_REGEX`, `DB_CONNECT_TIMEOUT`, `LOGIN_*`.
* Frontend: only `NEXT_PUBLIC_API_URL` is required; `NEXT_PUBLIC_DEMO_PASSWORD` is documented as local-only (it is public by definition).

### 3.8 Documentation
README, `frontend/README.md` (was create-next-app boilerplate), `docs/architecture.md`, `database.md`, `deployment.md`,
`ml_pipeline.md`, `iot_integration.md`, `demo/README.md` updated: repository link is now `Kolpi03/gridwise-ai`; deployment
URLs and the Vercel team name of the original author removed from instructions (kept only as history); claims that could
not be re-verified (MQTT against Mosquitto) are marked as such; model results now distinguish test vs operational accuracy.

### 3.9 Missing tests (added)
Portable XGBoost round trip, artifact ↔ report consistency, time-based lags with gaps, day-type occupancy profile, campus
clock robustness, rejected ingestion vs cache, login throttling, user/settings/building/days validation, production
secret refusal, CORS default. Still missing: MQTT worker integration test, Celery task test, Alembic upgrade on PostgreSQL in CI,
frontend unit tests (only E2E).

### 3.10 Performance
* The analytics layer builds one hourly pandas frame for the whole history and caches it (10 min / until new readings); fine for 302k rows, not for years of real data – move aggregation into SQL / materialised views.
* `/api/iot/ingest` invalidated that cache on every request, including rejected ones – fixed (stored readings only).
* `forecast_service.predict_building_frame` builds features row by row in Python (35 buildings × 168 steps) – acceptable now; vectorise for more buildings.
* `anomaly_service.run_detection` loads all existing anomalies into memory for de-duplication – fine at demo scale; use the unique constraint + `ON CONFLICT DO NOTHING` at scale.
* `recs()` sorts by priority after pagination (ordering only within a page) – noted.

## 4. Attribution and repository hygiene
* Git history has one commit; earlier documentation identifies `github.com/amlan-13767/gridwise-ai` as the source repository. The README now credits it and does not claim original authorship for the maintainer.
* **No LICENSE file** exists, so re-use terms are unstated. The maintainer should confirm permission/licence with the original author(s) before presenting or redistributing the code as their own.
* No secrets, personal data or credentials are tracked (see `security_report.md`). Model artifacts, reports, screenshots and the demo video are intentional assets and were kept.

## 5. Final state
`pytest` 61 passed; ruff clean; `tsc` clean; ESLint 0 problems; `next build` pass; Playwright smoke 8/8 pass. Docker image build
could not complete on this machine (the build container cannot reach `deb.debian.org` over HTTP – network restriction), so
the full compose stack was not run; artifact loading was verified inside `python:3.13-slim` instead. See `testing_report.md`.

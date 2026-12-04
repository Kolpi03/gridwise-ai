# Testing report

Run date: 2026-12-04 · Machine: Windows 11 · Python 3.13.18 (uv-managed venv, exact pinned requirements) · Node 24.19 / npm 11.17 · Docker 29.7.
The installed system Python 3.11 cannot satisfy the pinned NumPy 2.5.4 (requires ≥ 3.12), so a 3.13 venv was used (CI also uses 3.13).

## Summary
| Check | Before audit | After audit |
|---|---|---|
| `ruff check backend ml optimization iot scripts tests` | pass | **pass** |
| `python scripts/validate_data.py` | VALID | **VALID** |
| `pytest -q` | 19 passed, 4 failed, 29 errors (52 tests) | **61 passed, 0 failed** (61 tests) |
| `python scripts/evaluate_models.py` (artifact verification) | n/a (script only printed JSON) | **all consistency checks pass** |
| `npx tsc --noEmit` | pass | **pass** |
| `npm run lint` (ESLint) | 0 errors, 7 warnings | **0 errors, 0 warnings** |
| `npm run build` (Next.js production build) | pass | **pass** (22 routes) |
| `npm audit --omit=dev` | – | **0 vulnerabilities** |
| Playwright `e2e/smoke.spec.ts` (live local stack) | not run | **8 / 8 passed** |
| Playwright `e2e/production.spec.ts` | – | 9 skipped by design (needs `E2E_BASE_URL`/`E2E_API_URL` of your own deployment) |
| `docker compose config` | valid | **valid** |
| `docker build -f backend/Dockerfile .` | – | **not completed – environment** (see below) |
| Cross-platform model check (`python:3.13-slim`, Linux) | – | **XGBoost predictions bit-identical to Windows**; RF differs ≤ 5.3e-15 kW (float summation order) |

## Failures found and their root causes
| Failure(s) | Root cause | Fix |
|---|---|---|
| 29 errors + 2 ML failures: `XGBoostError: input stream corrupted` | XGBoost pickles embed a C++-stdlib-specific RNG state; Linux-pickled artifacts cannot load on Windows | portable bundle format (`ml/serialization.py`), artifacts converted losslessly (`ml_audit.md` §2) |
| `test_dashboard_aggregation_consistency`, `test_cooling`, `test_renewable` (only in the full run) | the ingestion test stores a reading at the real current time; `data_now()` took the global max timestamp, so all windows moved past the simulated history → empty results / 500 | median-of-meters campus clock + empty-window guard (real application bug; new regression test) |
| Teardown `PermissionError [WinError 32]` on `test_gridwise.db` | SQLite file deleted while the engine pool still held it (Windows) | `engine.dispose()` before unlink in `tests/conftest.py` |
| `test_login_works_for_bootstrapped_admin` | Windows path pasted into generated Python source (`C:\Users` → invalid `\U` escape) | use `Path.as_posix()` |
| `test_unreachable_database_is_reported_clearly` (timeout 120 s) | psycopg/libpq connection to a refused port hangs without `connect_timeout` on this OS | `DB_CONNECT_TIMEOUT` in the engine (real availability fix) |

No test was skipped, deleted or weakened. Two tests were changed in intent-preserving ways: the ML serialisation tests now
load through `load_bundle` (the same loader production uses), and the CORS test now asserts the configured origin is allowed and
both an arbitrary origin and a look-alike `gridwise-ai-*.vercel.app` origin are rejected (stricter than before).

## Tests added (9)
`test_xgboost_bundle_is_portable_and_round_trips`, `test_lags_are_time_based_when_history_has_gaps`,
`test_occupancy_profile_distinguishes_working_days_from_weekends`, `test_saved_artifacts_reproduce_reported_metrics`,
`test_campus_clock_not_moved_by_a_single_live_reading`, `test_rejected_ingestion_does_not_invalidate_analytics_cache`,
`test_login_throttled_after_repeated_failures`, `test_user_and_settings_patch_validation`,
`test_production_refuses_default_or_short_secret_key`.

## Not run / limitations
* **Docker image build:** `apt-get update` inside the build cannot reach `deb.debian.org` over HTTP from this machine
  (reproduced with a bare `python:3.13-slim` container; HTTPS to PyPI works). This is a local network restriction, not a
  project defect, but it means the image, the Compose stack (PostgreSQL, Redis, Mosquitto, Celery, MQTT worker) and the non-root
  user change were **not** exercised end-to-end here. Recommended: run `docker compose up --build` on a machine with normal network access.
* **PostgreSQL:** all automated tests use SQLite; Alembic/queries on PostgreSQL were not re-verified in this audit.
* **MQTT path / Celery tasks:** no automated tests; not run (no broker here).
* **`e2e/screenshots.spec.ts`** intentionally not run (it overwrites `demo/screenshots/`).
* **Python dependency audit** (`pip-audit`) not run.
* A full retrain (`scripts/train_models.py`) was deliberately **not** run: it would overwrite the committed artifacts/reports; instead the artifacts were verified against the reports.

## Exact commands used
```bash
python scripts/generate_data.py && python scripts/validate_data.py
ruff check backend ml optimization iot scripts tests
pytest -q
python scripts/evaluate_models.py
cd frontend && npx tsc --noEmit && npm run lint && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run build && npm audit --omit=dev
# E2E against a separate throwaway database
DATABASE_URL=sqlite:///./e2e_gridwise.db SECRET_KEY=<local value> python scripts/seed_database.py
DATABASE_URL=sqlite:///./e2e_gridwise.db SECRET_KEY=<same value> uvicorn backend.app.main:app --port 8000
cd frontend && npx next start -p 3000
npx playwright install chromium && npx playwright test e2e/smoke.spec.ts e2e/production.spec.ts
docker compose config -q && docker build -f backend/Dockerfile .
```

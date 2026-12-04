# Interview preparation – GRIDWISE AI

Answers are grounded in this repository's code (file references given). Be explicit in interviews that **all data is simulated**
and that you audited, fixed and documented the project; credit the original upstream implementation (see README credits).

## 1. Overall system architecture
* **Five parts:** Next.js client (`frontend/`), FastAPI API (`backend/app/`), offline ML (`ml/`, `scripts/`), optimisation
  (`optimization/`), IoT ingestion (`iot/`, `backend/app/iot/ingest.py`). PostgreSQL is the integration point.
* **Layering in the API:** `api/` routers do auth, validation (Pydantic) and response shaping; `services/` hold business logic;
  `models/tables.py` is the SQLAlchemy schema; `core/deps.py` provides `current_user`, `require(*roles)` and `zone_scope`.
* **Analytics performance:** `services/analytics.frame()` aggregates readings to an hourly per-meter pandas frame once and caches it
  (keyed on the max reading id, 10 min TTL, rebuild under a lock); a middleware (`core/cache.py`) caches GET responses per verified user for 180 s and clears on any write.
* **Why precompute forecasts?** Forecasts are written to the `forecasts` table by seeding, `POST /api/forecast/run` or an hourly Celery job, so page loads are cheap reads.
* **Safety by design:** recommendation mode only; optimisation runs need approval; no endpoint actuates equipment.

## 2. Complete ML lifecycle
1. **Generate** (`ml/data_generation/generate.py`): 35 buildings × 90 days × 15 min; behaviour from zone profiles, weather, schedules; injected anomaly labels.
2. **Validate** (`scripts/validate_data.py`): schema, ranges, kWh = kW × 0.25, 15-min regularity, no duplicates.
3. **Feature engineering + split + train** (`ml/forecasting/train.py`): hourly aggregation, lags, calendar/weather features; chronological split; 5 candidates per horizon.
4. **Select** on validation RMSE; **evaluate** on the untouched test set vs a baseline.
5. **Serialise** a bundle `{model, features, bld_mean, resid_std, version}` via `ml/serialization.py` (XGBoost as portable UBJSON).
6. **Verify** (`scripts/evaluate_models.py`): artifacts reproduce the reported metrics; operational re-scoring with serving inputs.
7. **Register/govern** (`services/model_service.py`): `model_versions` rows start `pending_review`; only a super admin promotes.
8. **Serve** (`services/forecast_service.py`): load once per process, build features at the origin, predict, store with intervals.
9. **Monitor:** `last_prediction_at`, solar backtest MAE on the renewable page. (Drift monitoring is a known gap.)

## 3. XGBoost vs LightGBM
| | XGBoost (used for 24 h / 7 d) | LightGBM (used for 1 h) |
|---|---|---|
| Tree growth | level-wise (depth-limited, `max_depth=6`) | leaf-wise (best-gain leaf first, `num_leaves=48`) |
| Split finding | histogram (`tree_method=auto→hist`) with quantile sketch | histogram, plus GOSS/EFB optimisations |
| Speed / memory | fast | usually faster, lower memory |
| Overfitting risk | lower by default (balanced trees) | leaf-wise trees can overfit small data → control `num_leaves`, `min_data_in_leaf` |
| Here | best validation RMSE at 24 h (2.264) and 7 d (2.617) | best at 1 h (1.391 vs XGBoost 1.394 – a tie) |
Both are gradient-boosted decision trees: each new tree fits the gradient of the loss (squared error → residuals) of the current ensemble, shrunk by the learning rate (0.06).
**Production lesson from this project:** never ship pickled XGBoost estimators across platforms – they embed a stdlib-specific RNG state; save with `save_model` (UBJSON/JSON).

## 4. Demand forecasting
* **Target:** hourly mean kW per building; separate models for 1 h, 24 h and 7 d horizons (direct strategy, no recursion).
* **Why lags ≥ horizon:** at origin `t0` the latest known value for target `T = t0 + h` is `y[T−h]`; `lag_b` adds the same hour one day earlier, `lag_c` the same hour one week earlier.
* **Baseline:** mean of the same building, local hour and weekday/weekend type in the training period.
* **Results (simulated):** test RMSE 1.62 / 2.15 / 2.80 kW vs baseline 2.70 / 2.70 / 2.69 → −40 % / −21 % / +4 %. Be ready to explain why the 7-day model loses on RMSE (weekly lags only, anomaly spikes dominate squared error) but wins on MAE (−33 %).
* **Intervals:** ±1.2816 σ of validation residuals (Gaussian 80 %); aggregates combine by root-sum-square. Measured coverage 91–97 % → conservative; improvement = conformal/quantile intervals.

## 5. Solar forecasting
* Target: campus generation (sum of 4 simulated arrays, 400 kWp). Features: irradiance, cloud cover, temperature, hour, day-of-year.
* Random Forest selected on validation (1.55 vs XGBoost 1.57); test RMSE 1.60 kW vs baseline 11.98.
* **Honest caveat:** generation is almost a deterministic function of irradiance in the simulator, and the test uses observed irradiance. With day-ahead climatology (what the API actually has) RMSE is 12.9 kW – worse than the baseline. The model is only as good as the weather forecast feeding it.

## 6. Anomaly detection
* **Seasonal robust z-score:** expected = median of the same building/hour/day-type; scale = 1.4826 × MAD (≈σ for Gaussian data, robust to the anomalies themselves); flag if z > 4 and observed > 1.25 × expected.
* **Rolling-mean jump:** observed / mean of the previous 24 h > 1.8 (uses `shift(1)` – no look-ahead).
* **Isolation Forest:** per zone on [ratio, z, hour]; isolates points that need few random splits; contamination 0.4 %.
* **Evaluation:** against injected labels at hourly granularity: P 96.1 %, R 94.4 %, F1 95.2 % (TP 471, FP 19, FN 28, TN 75,082).
  Standalone, the other two detectors have 100 % precision but recall 32 % / 59 % and find nothing the z-score misses → good talking point about ensembles that add complexity without value, and about in-sample threshold tuning.
* Anomalies are framed as investigation leads; reviews (`investigating/resolved/dismissed`) are audit-logged.

## 7. Feature engineering
Hourly aggregation from 15-min readings (mean kW); lags at h, h+24, 168 (or h+168); local-time calendar features (IST hour,
day-of-week, month, weekend, holiday list); weather (temperature, humidity); occupancy; zone code; building training-mean
(a target-encoding-like scale feature computed **only on training data**). Lags are taken by timestamp (`shift(k, freq="h")`) so
missing hours produce NaN (row dropped) instead of silently mis-aligned values.
At serving time, unknown future inputs are replaced by **what is knowable at the origin** (`ml/forecasting/exogenous.py`):
weather = 7-day same-hour mean; occupancy = 14-day mean for the same building, hour and day type (working day vs weekend/holiday).
The day-type detail mattered: without it the 24 h model's operational RMSE was 3.31 kW (worse than baseline); with it 2.13 kW.

## 8. Train/test split and leakage prevention
* Chronological split on unique timestamps (67/17/16 %), so the model never trains on the future; all buildings share the same cut-offs.
* Leakage controls: lags ≥ horizon; building means and baselines from train only; model selection on validation; test touched once.
* Tests: `test_time_split_chronological_no_overlap`, `test_no_future_leakage_in_lags`, `test_lags_are_time_based_when_history_has_gaps`.
* **Subtle leakage you should mention:** using *observed* future weather/occupancy as features. Training on observed values is fine, but evaluating with them is optimistic – this repo now reports an "operational" score with serving-time inputs.
* Improvement: rolling-origin (walk-forward) backtesting for variance estimates.

## 9. Model evaluation metrics
* **MAE:** average absolute error in kW – robust, interpretable.
* **RMSE:** square root of MSE; penalises large errors (anomaly spikes) – used for model selection.
* **MAPE:** relative error; undefined for zero targets (excluded); **sMAPE** explodes when both values are near zero (solar at night: 95 %).
* **R²:** share of variance explained; here even the baseline has R² 0.958 because the daily cycle dominates, so compare RMSE/MAE against the baseline rather than quoting R² alone.
* **Classification (anomalies):** precision, recall, F1, confusion matrix; with a 0.66 % label rate accuracy would be meaningless.
* **Interval coverage:** fraction of actuals inside the band – checks calibration of uncertainty.

## 10. OR-Tools optimisation (load shifting) – `optimization/load_scheduling.py`
Linear programme solved with GLOP (OR-Tools' simplex LP solver):
```
min  Σ_t tariff_t·grid_t + λ·waste_t + μ·Pmax
s.t. grid_t ≥ base_t + Σ_j x_jt − solar_t,   waste_t ≥ solar_t − base_t − Σ_j x_jt,   grid_t, waste_t ≥ 0
     Σ_t x_jt = E_j  (energy of each flexible load conserved)
     0 ≤ x_jt ≤ cap_j inside the permitted window, 0 outside
     Pmax ≥ grid_t,   optional grid_t ≤ peak_cap
```
Inputs (`services/optimization_service.build_inputs`): 24 h campus forecast, solar forecast, tariff slabs (peak 18–22 h at ₹8.5),
flexible loads = hostel pumps (6 kW each, window 05–19) and 4 % of academic daytime load (window 06–22). Essential loads stay in
`base_t` and are never variables. Outputs: baseline vs optimised cost and peak, per-load shifts with reasons; infeasible scenarios are
reported, not hidden. Tests check energy conservation, capacity, windows, energy balance, cost not worse, infeasibility handling.

## 11. SciPy optimisation (cooling) – `optimization/cooling_optimizer.py`
`scipy.optimize.linprog(method="highs")`: variable x_t ∈ [lo_t, 1] = fraction of required cooling served; lo_t = 1 for occupied
hours (comfort) or critical server rooms, otherwise the setback floor (`setback_min_fraction`, default 0.25); minimise Σ tariff_t·load_t·x_t.
Be candid: the constraints are independent per hour, so the optimum is simply each lower bound – the LP is a transparent,
extensible formulation (ready for coupling constraints such as pre-cooling or ramp limits) rather than a hard optimisation today.

## 12. FastAPI model inference
* Bundles are loaded lazily once per process (`forecast_service.load_model`, module-level cache) – avoids reloading 1–2 MB models per request.
* Feature construction mirrors training (same constant `FEATURES` list from `ml/forecasting/constants.py`; same exogenous code as evaluation).
* Predictions are clipped at 0, stored with intervals and model version, and served by read endpoints; heavy work runs in Celery or admin-triggered POSTs.
* Sync endpoints run in FastAPI's thread pool; the pool is bounded (`API_THREADS`) to cap pandas memory on small hosts.

## 13. PostgreSQL integration
SQLAlchemy 2 ORM (`Mapped[...]` models), `psycopg` 3 driver (`postgresql+psycopg://`), `pool_pre_ping`, connect timeout;
Alembic migrations run by `backend/app/bootstrap.py` (adopts a pre-existing `create_all` schema with `stamp head`). Integrity:
unique `(meter_id, timestamp)` for idempotent ingestion, FK constraints, `RESTRICT` deletes, indexes on time columns. Time-bucketing
helpers are dialect-aware (`services/analytics.utc_hour`, `services/sqlutil.py`) so the same code runs on SQLite (tests) and PostgreSQL.
Scale-up path: partition `energy_readings` by time (or TimescaleDB), continuous aggregates instead of the in-memory pandas frame.

## 14. MQTT and real-time IoT data flow
Device → MQTT topic `gridwise/campus/<zone>/<building>/<meter>` (JSON + `device_key`) → authenticated Mosquitto →
`iot/mqtt/worker.py` (paho-mqtt, auto-reconnect) → `ingest()`: Pydantic schema → known/active meter → HMAC device key
(`hmac.compare_digest`) → source label check → timestamp checks (future rejected, > 1 h late = `delayed`) → plausibility (`suspect`) →
dedupe → insert with `quality_status`. The same function serves `POST /api/iot/ingest`. Device status = online/stale/offline from
`last_seen`. Dashboards use a campus clock = median of per-meter latest readings, so a few live meters cannot distort the time window.
Production hardening to mention: TLS, per-device broker ACLs, per-device random keys instead of HMAC(SECRET_KEY, id).

## 15. Docker deployment
`backend/Dockerfile`: `python:3.13-slim` + `libgomp1` (OpenMP for LightGBM/XGBoost), pinned requirements, regenerates the simulated
dataset at build time, runs as a non-root user; CMD runs the bootstrap (migrate → first admin → optional seed) as a separate short-lived
process, then `uvicorn`. `docker-compose.yml`: PostgreSQL 16 (healthcheck), Redis 7, Mosquitto 2 (password file generated at start),
API, Celery worker with beat, MQTT ingest worker – ports bound to localhost, dev-only fallback secrets. `ENVIRONMENT=production`
refuses SQLite and weak secrets. CI (`.github/workflows/ci.yml`): ruff → generate/validate/train → pytest; frontend `npm ci` → tsc → eslint → build.

## 16. Likely follow-up questions (short answers)
* *How do you know there is no leakage?* Lags ≥ horizon, train-only statistics, chronological split, unit tests that check lag alignment by timestamp, plus operational re-scoring with serving-time inputs.
* *Biggest bug you found?* Cross-platform XGBoost pickles (RNG-state text format) – diagnosed by splitting the booster snapshot and swapping one config field; fixed with a portable format and verified bit-identical on Linux and Windows.
* *Most important ML finding?* Offline metrics hid a train/serve skew: weekday occupancy fed on weekends made the 24 h model worse than the baseline in production; fixed by a day-type-aware profile shared by serving and evaluation.
* *What would you do with real data?* Authorisation and privacy review, real weather forecasts, walk-forward evaluation, per-building calibration of intervals, anomaly thresholds validated on labelled incidents, drift monitoring and scheduled retraining with human review.

# ML pipeline

All data is SIMULATED; every number below describes the simulator, not a real campus. The full critical review is in
[`ml_audit.md`](ml_audit.md).

## Steps
1. **Data** – `scripts/generate_data.py` writes 302,400 15-minute rows (35 buildings × 90 days, seed 42) to `data/synthetic/`;
   `scripts/validate_data.py` checks schema, ranges, labels, duplicates and the 15-minute grid.
2. **Training** – `scripts/train_models.py` (`ml/forecasting/train.py`, `ml/renewable/solar.py`, `ml/anomaly_detection/detect.py`)
   trains every candidate, selects by **validation** RMSE, writes bundles to `ml/models/*.joblib` and metrics to `ml/reports/*.json`.
3. **Verification** – `scripts/evaluate_models.py` reloads the saved bundles, rebuilds features from the dataset and checks
   that test/validation metrics, residual σ and building means match the reports (they do, to 1e-6), then scores the models
   with serving-time inputs and each anomaly detector alone → `ml/reports/verification_report.json`.
4. **Serving** – `backend/app/services/forecast_service.py` loads bundles once per process (`ml/serialization.load_bundle`),
   builds features at the forecast origin (lags by timestamp, weather climatology, day-type occupancy profile from
   `ml/forecasting/exogenous.py`) and stores forecasts with 80 % nominal intervals. Celery re-runs inference hourly.
5. **Governance** – trained models are registered as `pending_review`; only a Super Administrator can promote them.

## Demand forecasting
* Target: hourly mean power (kW) per building. Horizons 1 h, 24 h, 7 d (168 h) – a separate model per horizon.
* Features: `lag_a = y[T−h]`, `lag_b = y[T−h−24]`, `lag_c = y[T−168]` (7 d: `y[T−336]`), local hour, day-of-week, month,
  weekend, holiday, temperature, humidity, occupancy, zone code, building mean (computed on the training period only).
  Lags are looked up by timestamp, so a gap in history drops the row instead of shifting it.
* Split: chronological 67 / 17 / 16 % of unique hours (train to 2026-10-14 07:00 UTC, validation to 2026-10-29 14:00, test after). No shuffling.
* Candidates: hourly-average baseline (building × hour × weekend mean from train), Linear Regression, Random Forest, XGBoost, LightGBM (seed 42).
* Interval: ±1.2816 × σ of validation residuals (nominal 80 %; measured test coverage 91–97 %, i.e. conservative).

## Solar forecasting
Campus generation (4 simulated arrays, 400 kWp) from irradiance, cloud cover, temperature, hour, day-of-year (+ constant
capacity). Baseline = hour-of-day mean; candidates Random Forest and XGBoost; chronological 67/17/16 % split.

## Anomaly detection
Hourly per-building power vs a seasonal baseline (median of the same building, local hour and weekday/weekend type):
robust z-score (MAD × 1.4826, floor 3 % of expected) with z > 4 and ratio > 1.25; rolling 24 h mean jump (ratio > 1.8 and > 1.3 × expected);
Isolation Forest per zone on [ratio, z, hour] (contamination 0.4 %, ratio > 1.2). Evaluated against injected labels.

## Results (held-out test, kW)
| Horizon | Baseline RMSE | Selected | Test RMSE | MAE | R² | Operational RMSE* |
|---|---|---|---|---|---|---|
| 1 h | 2.70 | LightGBM | 1.62 | 0.77 | 0.985 | 1.61 |
| 24 h | 2.70 | XGBoost | 2.15 | 0.82 | 0.974 | 2.13 |
| 7 d | 2.69 | XGBoost | 2.80 | 0.92 | 0.955 | 2.80 (baseline better on RMSE) |
| Solar | 11.98 | Random Forest | 1.60 | 0.86 | 0.9997 | 12.91 (baseline better) |

\* Operational = test set re-scored with the inputs the API has at forecast time (weather climatology, occupancy profile)
instead of observed future values. Anomaly detection vs injected labels: precision 96.1 %, recall 94.4 %, F1 95.2 %
(TP 471, FP 19, FN 28, TN 75,082), in-sample. Source of truth: `ml/reports/*.json`.

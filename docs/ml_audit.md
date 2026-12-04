# ML audit

Scope: `ml/`, `scripts/{generate_data,validate_data,train_models,evaluate_models}.py`, `backend/app/services/{forecast,anomaly,model}_service.py`.
Environment used: Python 3.13.18, pandas 3.1.1, NumPy 2.5.4, scikit-learn 1.9.1, XGBoost 3.4.1, LightGBM 4.7.0 (exactly the
pinned versions) on Windows 11, plus a Linux (`python:3.13-slim`) cross-check. **All data is simulated.** Every number here was
measured during the audit; none were edited. Machine-readable results: `ml/reports/forecast_evaluation.json` (training),
`ml/reports/verification_report.json` (this audit).

## 1. Summary of findings
| # | Severity | Finding | Status |
|---|---|---|---|
| M1 | **Critical** | Both XGBoost artifacts (`demand_24_hours`, `demand_7_days`) failed to load on Windows with `XGBoostError: input stream corrupted`; every forecast endpoint, the seed and 29 tests failed. | **Fixed** |
| M2 | **High** | Serving-time occupancy used an hour-only 7-day average, mixing weekdays with weekends/holidays. Operational 24 h RMSE was 3.31 kW, **worse than the 2.70 kW baseline**, although the report claimed −21 %. | **Fixed** (2.13 kW) |
| M3 | High | Test metrics use *observed* future weather/occupancy (oracle exogenous inputs) – not available at forecast time. | Quantified (see §4); serving inputs now shared with evaluation |
| M4 | High | Solar test RMSE 1.60 kW / R² 0.9997 relies on observed irradiance; with day-ahead climatology it is 12.91 kW, worse than the 11.98 kW baseline. | Documented; needs a weather-forecast feed |
| M5 | Medium | 7-day model: RMSE +4 % vs baseline (MAE −33 %). | Documented (was already reported honestly) |
| M6 | Medium | Rolling-mean and Isolation Forest detectors add **zero** detections beyond the z-score; all 490 flags are z-score flags. Thresholds tuned in-sample. | Documented; per-detector metrics + F1 + TN added to the report |
| M7 | Medium | "80 %" prediction intervals cover 90.7 % / 96.3 % / 97.1 % of test points (1 h / 24 h / 7 d). | Documented |
| M8 | Low | Lag features shifted by row position (correct only without gaps), while serving looks up by timestamp. | Fixed (timestamp-based; identical on gap-free data) |
| M9 | Low | `scripts/evaluate_models.py` only printed the JSON reports; nothing verified artifacts. | Fixed (real verification script) |
| M10 | Low | No R², F1 or confusion matrix anywhere. | Added (verification report, anomaly report) |
| M11 | Info | Hard-coded solar capacity `400.0` in two serving paths; `pandas` `dt.dayofweek` deprecation warnings (pandas 4). | Capacity now from `CAPACITY_KW`; deprecation noted |

## 2. M1 – non-portable XGBoost artifacts (root cause)
* Symptom: `joblib.load("ml/models/demand_24_hours.joblib")` → `XGBoostError: input stream corrupted`. LightGBM and Random Forest bundles loaded.
* Ruled out: file damage (working-tree bytes identical to the Git blobs; Git classified them as binary), line endings (no CRLF patterns), structural corruption (the embedded UBJSON parsed fully; trees/keys/types identical to a freshly trained model).
* Isolation: splitting the booster snapshot into its `Model` and `Config` halves – the 400 trees load fine; `Config` fails. Replacing **only** `learner.generic_param.rng_state` makes it load.
* Cause: pickling an XGBoost estimator stores a memory snapshot including the C++ `std::mt19937` state as text. The stored state has 625 decimal tokens (libstdc++ format – the models were trained on Linux); the Windows build writes/reads a different encoding. XGBoost documents `save_model`/UBJSON as the portable format; pickles are not.
* Fix: `ml/serialization.py` stores XGBoost estimators as portable UBJSON bytes + constructor params and rebuilds them on load; training (`train.py`, `solar.py`), serving (`forecast_service.load_model`) and tests use it. The two artifacts were converted from the intact `Model` half (no retraining).
* Verification: converted models reproduce the committed test/validation MAE, RMSE, MAPE, sMAPE, residual σ and building means to 1e-6 (`evaluate_models.py`), and give **bit-identical** predictions on Linux and Windows. New test `test_xgboost_bundle_is_portable_and_round_trips`.

## 3. Algorithms, features, targets and methodology
### Demand forecasting (`ml/forecasting/train.py`)
| Algorithm | Why it is a candidate |
|---|---|
| Historical hourly average (building × local hour × weekend) | the bar every model must clear; captures the strong daily/weekly profile |
| Linear Regression | interpretable linear benchmark on lags/calendar/weather |
| Random Forest (120 trees, depth 14, min leaf 3) | non-linear interactions, robust, little tuning |
| XGBoost (400 trees, depth 6, η 0.06, subsample/colsample 0.9) | gradient boosting, strong on tabular data, level-wise growth, regularised |
| LightGBM (400 trees, 48 leaves, η 0.06) | gradient boosting with histogram + leaf-wise growth – fast, often best on tabular data |

* **Target:** hourly mean `power_demand_kw` per building. One model per horizon, pooled over all 35 buildings.
* **Features (13):** `lag_a=y[T−h]`, `lag_b=y[T−h−24]`, `lag_c=y[T−168]` (7 d: `y[T−336]`), hour, dow, month, is_weekend, is_holiday, temperature, humidity, occupancy, zone_code, bld_mean.
* **Leakage controls:** every lag ≥ horizon (the newest lag is the last value known at the origin); `bld_mean` computed on the training period only; baseline fitted on train only; selection on validation, test used only for reporting. Tests: `test_no_future_leakage_in_lags`, `test_time_split_chronological_no_overlap`, `test_lags_are_time_based_when_history_has_gaps`.
* **Remaining leakage-like issue (M3):** temperature, humidity and occupancy are the observed values at T. At serving time they are estimates. §4 measures the impact.
* **Split:** chronological on unique hours: train 2026-08-15 → 2026-10-14 07:00 UTC (67 %), validation → 2026-10-29 14:00 (17 %), test → 2026-11-12 (16 %); 12,110 test rows per horizon.
* **Model selection:** lowest validation RMSE. 1 h: LightGBM (val 1.391) vs XGBoost (1.394) – effectively a tie.
* **Intervals:** ±1.2816 σ of validation residuals; zone/campus aggregates combine building half-widths by root-sum-square (assumes independent errors).
* **Reproducibility:** generator seeded (42) and reproducible across OSes (metrics reproduced on Windows from Linux-trained models); all estimators seeded; `n_jobs=-1` tree models are deterministic for a fixed seed.

### Solar forecasting (`ml/renewable/solar.py`)
Target: campus solar kW (sum of 4 arrays). Features: irradiance, cloud_cover, temperature, hour, doy, capacity_kw (constant –
carries no information). Baseline: hour-of-day mean. Candidates: Random Forest (80 trees, depth 12) and XGBoost (300 trees, depth 5).
Split 67/17/16 % chronological. **Caveats:** `doy` in the test period lies outside the training range (trees cannot extrapolate);
sMAPE is meaningless at night (XGBoost 95.5 % from near-zero predictions vs zero) – use MAE/RMSE or daylight-only metrics.

### Anomaly detection (`ml/anomaly_detection/detect.py`)
* Seasonal robust z-score: expected = median of the same building/local hour/day type; σ = 1.4826 × MAD (floor 3 % of expected); flag z > 4 and ratio > 1.25.
* Rolling-mean jump: y / mean of the previous 24 h (shifted by one, no look-ahead) > 1.8 and ratio > 1.3.
* Isolation Forest per zone on [ratio, z, hour], contamination 0.004, then ratio > 1.2.
* Ground truth: anomalies injected by the generator (overnight loads, spikes, steps + 3 deterministic demo events), aggregated to hours (max).
* Caveat: the median/MAD baseline is computed over the whole window including the evaluated points (transductive), and thresholds were chosen on this data – results are in-sample.

## 4. Measured results
### Demand (kW, test set)
| Horizon | Model | MAE | RMSE | MAPE % | R² | Baseline RMSE (R²) | Operational RMSE (current serving) | Operational RMSE (previous serving) |
|---|---|---|---|---|---|---|---|---|
| 1 h | LightGBM | 0.774 | 1.624 | 3.63 | 0.985 | 2.702 (0.958) | **1.607** | 1.691 |
| 24 h | XGBoost | 0.823 | 2.146 | 3.91 | 0.974 | 2.702 (0.958) | **2.125** | 3.305 |
| 7 d | XGBoost | 0.917 | 2.795 | 3.93 | 0.955 | 2.686 (0.959) | **2.802** | 2.826 |

All candidates (test RMSE / validation RMSE): 1 h – LR 2.316/3.035, RF 1.871/1.821, XGB 1.759/1.394, LGBM 1.624/1.391;
24 h – LR 2.481/3.575, RF 2.202/2.571, XGB 2.146/2.264, LGBM 2.159/2.496; 7 d – LR 2.648/3.344, RF 2.967/2.749, XGB 2.795/2.617, LGBM 2.990/2.758.
Note R² is high even for the baseline (0.958) because the daily profile dominates the variance; RMSE/MAE vs baseline are the informative comparison.

**M2 diagnosis (24 h model).** Ablation on the test set: replacing observed weather with climatology → RMSE 2.134 (no
loss); replacing occupancy with the old hour-only average → 3.320; with a day-type-aware profile → 2.139. The model uses
occupancy as a working-day signal, and the old serving code fed weekday occupancy on weekends and holidays. Fix
(`ml/forecasting/exogenous.py`): occupancy = mean over the last 14 days for the same building, local hour and day type
(working day vs weekend/holiday – known in advance from the calendar/timetable). Evaluation and serving share this code.

### Solar (kW, test set)
| Model | MAE | RMSE | R² | Daylight-only RMSE | Operational RMSE (climatology weather) |
|---|---|---|---|---|---|
| Hour-of-day baseline | 6.000 | 11.982 | 0.984 | – | – |
| Random Forest (selected) | 0.860 | 1.605 | 0.9997 | 2.212 | **12.906** |
| XGBoost | 0.859 | 1.565 | – | – | – |

### Anomaly detection (hourly, 75,600 building-hours, label rate 0.66 %)
| Detector | Precision | Recall | F1 | TP | FP |
|---|---|---|---|---|---|
| Combined (any rule) | 0.961 | 0.944 | 0.952 | 471 | 19 |
| Robust z-score alone | 0.961 | 0.944 | 0.952 | 471 | 19 |
| Rolling-mean jump alone | 1.000 | 0.315 | 0.479 | 157 | 0 |
| Isolation Forest alone | 1.000 | 0.591 | 0.743 | 295 | 0 |
Confusion matrix (combined): TP 471, FP 19, FN 28, TN 75,082. Flags found only by the rolling rule: 0; only by Isolation Forest: 0.

### Prediction-interval coverage (nominal 80 %)
| Horizon | Half-width | Coverage | Academic | Hostel | Residential |
|---|---|---|---|---|---|
| 1 h | 1.77 kW | 90.7 % | 82.9 % | 96.8 % | 81.4 % |
| 24 h | 2.90 kW | 96.3 % | 92.2 % | 98.7 % | 94.9 % |
| 7 d | 3.35 kW | 97.1 % | 93.4 % | 99.1 % | 96.8 % |

## 5. Model quality checklist
| Item | Result |
|---|---|
| MAE / MSE / RMSE / R² | MAE, RMSE, MAPE, sMAPE in training reports; R² (and RMSE² = MSE) in `verification_report.json` |
| Confusion matrix | anomaly report now includes TP/FP/FN/TN (classification only applies to anomalies) |
| Random seeds | generator 42; all estimators `random_state=42` |
| Reproducibility | dataset and metrics reproduced on a different OS from scratch (identical to 1e-6) |
| Serialization | portable bundles (`ml/serialization.py`); round-trip and cross-platform verified |
| Inference consistency | artifacts ↔ reports ↔ pipeline verified; serving and evaluation share exogenous-input code; test `test_saved_artifacts_reproduce_reported_metrics` |
| Dependency versions | ML libraries pinned in `requirements.txt` to the versions the artifacts were trained with (verified: models load and reproduce under those pins) |

## 6. Limitations and technically justified improvements
1. **Weather inputs:** integrate a numerical weather forecast (e.g. day-ahead irradiance/temperature) for solar and demand; until then the solar model should not be presented as accurate.
2. **7-day horizon:** try a seasonal-naive/LightGBM blend, direct multi-output models or a robust loss (Huber) since RMSE is driven by anomaly tails; select on a metric aligned with the use case (MAE if typical error matters more than spikes).
3. **Intervals:** replace the constant Gaussian band with split-conformal intervals per building/zone (calibrated on validation residuals) or LightGBM quantile models; verify coverage on test.
4. **Training data:** exclude labelled/injected anomalies from training targets or use robust losses; otherwise spikes inflate residual σ and bias the models.
5. **Validation scheme:** a single chronological split over 90 days; use rolling-origin (walk-forward) backtests to get variance estimates.
6. **Anomaly detection:** evaluate on held-out time windows with thresholds fixed beforehand; drop or re-weight the redundant detectors; event-level (not hour-level) metrics are closer to how operators use alerts.
7. **Feature hygiene:** drop the constant `capacity_kw`; replace `doy` with smooth seasonal terms or clear-sky irradiance; for real data, add per-building models or building embeddings rather than one pooled model with `bld_mean`.
8. **Real data:** every result above is about the simulator, whose loads are generated from the very features the models use. Real accuracy will be lower and must be measured on authorised meter data.

## 7. How to reproduce
```bash
python scripts/generate_data.py && python scripts/validate_data.py
python scripts/evaluate_models.py     # verifies committed artifacts; writes ml/reports/verification_report.json
pytest -q tests/ml
python scripts/train_models.py        # optional full retrain (overwrites ml/models and ml/reports)
```

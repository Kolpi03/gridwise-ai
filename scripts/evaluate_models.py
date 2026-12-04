"""Independent verification of the SAVED model artifacts (does not retrain and does not modify the training reports).

1. Consistency: load every artifact with the serving loader, rebuild features from the (reproducible) dataset with the
   training pipeline's own functions, recompute validation/test metrics and compare them with ml/reports/*.json.
   A match proves the committed artifact, the report and the current pipeline/dataset belong together.
2. Operational skew: training/test rows use the OBSERVED temperature/humidity/occupancy/irradiance at the target hour,
   but at serving time those are unknown. Re-score the test set with exactly the inputs the API builds at the forecast
   origin (ml/forecasting/exogenous.py, origin = target - horizon) to measure realistic accuracy. The previous serving
   behaviour (hour-only 7-day occupancy average) is also scored for comparison.
3. Anomaly detection: precision/recall/F1 and confusion matrix overall and for each detector on its own.

Writes ml/reports/verification_report.json. All results are on SIMULATED data.
Usage: python scripts/generate_data.py && python scripts/evaluate_models.py
"""
import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd

from ml.common import MODELS, REPORTS, load_readings, metrics
from ml.serialization import load_bundle
from ml.forecasting import train as T
from ml.forecasting.constants import FEATURES, HORIZONS
from ml.forecasting.exogenous import IST, OccupancyProfile, weather_climatology
from ml.data_generation.generate import HOLIDAYS
from ml.renewable.constants import FEATURES as SFEAT
from ml.renewable.solar import solar_hourly
from ml.anomaly_detection.detect import confusion, detect, rules

TOL = 1e-6  # relative tolerance when comparing with the training report


def r2(y, p):
    y, p = np.asarray(y, float), np.asarray(p, float)
    ss = float(((y - y.mean()) ** 2).sum())
    return float(1 - ((y - p) ** 2).sum() / ss) if ss else None


def full_metrics(y, p):
    return dict(metrics(y, p), r2=r2(y, p))


def same(a, b):
    return a is None and b is None or (a is not None and b is not None and math.isclose(a, b, rel_tol=TOL, abs_tol=1e-9))


def same_hour_climatology(series: pd.Series, horizon_h: int) -> pd.Series:
    """For each target time t: mean of the 7 most recent values at the same hour-of-day that were already observed at
    the forecast origin t - horizon_h (what forecast_service._climatology uses). Index must be an hourly DatetimeIndex."""
    days_back = math.ceil(horizon_h / 24)
    by_hour = series.groupby(series.index.hour, group_keys=False).apply(lambda s: s.rolling(7, min_periods=1).mean())
    return by_hour.reindex(series.index).shift(24 * days_back, freq="h").reindex(series.index)


def serving_inputs(h: pd.DataFrame, te: pd.DataFrame, hz: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Replace temperature/humidity/occupancy in test rows by what forecast_service computes at origin = ts - hz.
    Returns (current serving behaviour, previous hour-only occupancy behaviour)."""
    naive = lambda s: pd.to_datetime(s).dt.tz_localize(None) if getattr(pd.to_datetime(s).dt, "tz", None) else pd.to_datetime(s)
    wx = h.groupby("ts")[["temperature", "humidity"]].mean().reset_index()
    wx["timestamp"] = naive(wx.ts)
    occ = h[["building_id", "ts", "occupancy"]].assign(timestamp=naive(h.ts))
    cur, old = te.copy(), te.copy()
    t_naive = naive(te.ts)
    for origin, idx in t_naive.groupby(t_naive - pd.Timedelta(hours=hz)).groups.items():
        wc = weather_climatology(wx, origin)
        prof = OccupancyProfile(occ, origin, HOLIDAYS)
        o7 = occ[(occ.timestamp > origin - pd.Timedelta(days=7)) & (occ.timestamp <= origin)]
        hour_only = o7.assign(hr=(o7.timestamp + IST).dt.hour).groupby(["building_id", "hr"]).occupancy.mean()
        for i in idx:
            lt = t_naive[i] + IST
            for frame in (cur, old):
                frame.at[i, "temperature"] = wc.temperature.get(lt.hour, 28)
                frame.at[i, "humidity"] = wc.humidity.get(lt.hour, 70)
            cur.at[i, "occupancy"] = prof.at(te.at[i, "building_id"], lt)
            old.at[i, "occupancy"] = hour_only.get((te.at[i, "building_id"], lt.hour), 0)
    return cur, old


def verify_demand(df, rep_path=REPORTS / "forecast_evaluation.json"):
    rep = json.loads(rep_path.read_text())
    h = T.hourly(df)
    a, b = T.split_bounds(h.ts)
    bld_mean = h[h.ts < a].groupby("building_id").y.mean().to_dict()
    out = {}
    for name, hz in HORIZONS.items():
        bundle = load_bundle(MODELS / f"demand_{name}.joblib")
        f = T.make_features(h, hz, bundle["bld_mean"])
        va, te = f[(f.ts >= a) & (f.ts < b)], f[f.ts >= b]
        tr = f[f.ts < a]
        sel = rep["horizons"][name]["selected_by_validation_rmse"]
        expect = rep["horizons"][name][sel]
        m_te = full_metrics(te.y, bundle["model"].predict(te[FEATURES]))
        m_va = full_metrics(va.y, bundle["model"].predict(va[FEATURES]))
        resid = float(np.std(va.y - bundle["model"].predict(va[FEATURES])))
        checks = dict(selected_model_matches=bundle["name"] == sel,
                      bld_mean_matches=all(math.isclose(bundle["bld_mean"][k], v, rel_tol=1e-9) for k, v in bld_mean.items()),
                      test_metrics_match=all(same(m_te[k], expect[k]) for k in ("mae", "rmse", "mape", "smape")),
                      val_metrics_match=all(same(m_va[k], expect["val"][k]) for k in ("mae", "rmse")),
                      resid_std_matches=same(resid, bundle["resid_std"]))
        base = full_metrics(te.y, T.baseline_predict(tr, te))
        # operational re-score: replace observed exogenous features by what the API can know at the forecast origin
        te_cur, te_old = serving_inputs(h, te.reset_index(drop=True), hz)
        m_op = full_metrics(te_cur.y, bundle["model"].predict(te_cur[FEATURES]))
        m_old = full_metrics(te_old.y, bundle["model"].predict(te_old[FEATURES]))
        out[name] = dict(model=bundle["name"], version=bundle["version"], checks=checks, test=m_te, val=m_va,
                         baseline_test=base, test_operational_serving_inputs=m_op,
                         test_operational_previous_hour_only_occupancy=m_old,
                         operational_rmse_change_pct=(m_op["rmse"] / m_te["rmse"] - 1) * 100,
                         operational_vs_baseline_rmse_pct=(1 - m_op["rmse"] / base["rmse"]) * 100,
                         n_test_rows=int(len(te)))
    return out


def verify_solar(df, rep_path=REPORTS / "solar_evaluation.json"):
    rep = json.loads(rep_path.read_text())
    bundle = load_bundle(MODELS / "solar.joblib")
    s = solar_hourly(df)
    n = len(s)
    va, te = s.iloc[int(n * .67):int(n * .84)], s.iloc[int(n * .84):]
    sel = rep["metrics"]["selected_by_validation_rmse"]
    expect = rep["metrics"][sel]
    m_te = full_metrics(te.y, bundle["model"].predict(te[SFEAT]))
    m_va = full_metrics(va.y, bundle["model"].predict(va[SFEAT]))
    checks = dict(selected_model_matches=bundle["version"] == f"solar-{sel}-{rep['version']}",
                  test_metrics_match=all(same(m_te[k], expect[k]) for k in ("mae", "rmse", "mape", "smape")),
                  val_metrics_match=all(same(m_va[k], expect["val"][k]) for k in ("mae", "rmse")),
                  resid_std_matches=same(float(np.std(va.y - bundle["model"].predict(va[SFEAT]))), bundle["resid_std"]))
    daylight = te.irradiance > 0
    m_day = full_metrics(te.y[daylight], bundle["model"].predict(te[SFEAT])[daylight.values])
    w = s.set_index("ts")
    te_op = te.copy()
    for col in ("irradiance", "cloud_cover", "temperature"):
        te_op[col] = te_op.ts.map(same_hour_climatology(w[col], 24))  # day-ahead forecast, as in forecast_service.solar_predict
    m_op = full_metrics(te_op.y, np.clip(bundle["model"].predict(te_op[SFEAT]), 0, None))
    tr = s.iloc[:int(n * .67)]
    base = full_metrics(te.y, te.hour.map(tr.groupby("hour").y.mean()))
    return dict(model=bundle["version"], checks=checks, test=m_te, val=m_va, test_daylight_only=m_day, baseline_test=base,
                test_operational_climatology_weather=m_op,
                note="smape is undefined-ish at night (0 vs tiny predictions); use MAE/RMSE or daylight-only metrics.")


def verify_anomaly(df, rep_path=REPORTS / "anomaly_evaluation.json"):
    rep = json.loads(rep_path.read_text())
    h, a = detect(df)
    lab = h.label == 1
    r = rules(h)
    stat, sudden, iso = r["seasonal_robust_zscore"], r["rolling_mean_jump"], r["isolation_forest"]
    overall = confusion(h.flag, lab)
    return dict(checks=dict(overall_matches_report=overall["tp"] == rep.get("tp") and overall["fp"] == rep.get("fp") and overall["fn"] == rep.get("fn")),
                overall=overall,
                standalone=dict(seasonal_robust_zscore=confusion(stat, lab), rolling_mean_jump=confusion(sudden, lab),
                                isolation_forest=confusion(iso, lab)),
                unique_contribution=dict(rolling_mean_jump_only=int((sudden & ~stat).sum()), isolation_forest_only=int((iso & ~stat).sum())),
                label_rate=float(lab.mean()), hours=int(len(h)),
                note="In-sample: thresholds were chosen on the same simulated data they are scored on; labels are injected anomalies.")


def main():
    df = load_readings()
    out = dict(data="SIMULATED", demand=verify_demand(df), solar=verify_solar(df), anomaly=verify_anomaly(df))
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "verification_report.json").write_text(json.dumps(out, indent=2))
    ok = True
    for name, r in out["demand"].items():
        print(f"demand {name:8s} {r['model']:14s} checks={r['checks']}")
        print(f"   test RMSE {r['test']['rmse']:.3f} R2 {r['test']['r2']:.3f} | baseline RMSE {r['baseline_test']['rmse']:.3f}"
              f" | operational RMSE {r['test_operational_serving_inputs']['rmse']:.3f} ({r['operational_rmse_change_pct']:+.1f}%)"
              f" | previous hour-only occupancy {r['test_operational_previous_hour_only_occupancy']['rmse']:.3f}")
        ok &= all(r["checks"].values())
    s = out["solar"]
    print(f"solar {s['model']} checks={s['checks']}\n   test RMSE {s['test']['rmse']:.3f} R2 {s['test']['r2']:.3f}"
          f" | baseline {s['baseline_test']['rmse']:.3f} | operational (climatology weather) RMSE {s['test_operational_climatology_weather']['rmse']:.3f}")
    ok &= all(s["checks"].values())
    an = out["anomaly"]
    print(f"anomaly checks={an['checks']} overall P={an['overall']['precision']:.3f} R={an['overall']['recall']:.3f} F1={an['overall']['f1']:.3f}")
    for k, v in an["standalone"].items():
        print(f"   {k:24s} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1']:.3f} tp={v['tp']} fp={v['fp']}")
    print("   unique flags beyond z-score:", an["unique_contribution"])
    ok &= all(an["checks"].values())
    print("ALL ARTIFACT CONSISTENCY CHECKS PASSED" if ok else "CONSISTENCY CHECK FAILURE - see verification_report.json")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

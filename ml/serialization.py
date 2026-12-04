"""Portable (de)serialisation of model bundles (dicts saved with joblib).

Why this exists: pickling an XGBoost estimator stores a full *memory snapshot* of the booster, which includes the C++
`std::mt19937` RNG state as text. That text format is C++-standard-library specific (libstdc++ on Linux writes 625 decimal
tokens, the MSVC build on Windows writes a different encoding), so a bundle pickled on Linux fails to unpickle on Windows
with `XGBoostError: input stream corrupted` (and vice versa). XGBoost documents `save_model` / UBJSON as the portable format.

Bundles therefore store XGBoost estimators as their portable UBJSON model bytes plus the sklearn constructor parameters and
rebuild the estimator on load. The trees, base score and feature names are fully preserved, so predictions are identical.
Other estimators (scikit-learn, LightGBM) are pickled unchanged. Training and serving must both use these helpers.
"""
import os
import tempfile
from pathlib import Path

import joblib

XGB_KEY = "__xgboost_ubj__"


def _is_xgb(model) -> bool:
    return type(model).__module__.split(".")[0] == "xgboost"


def xgb_to_portable(model) -> dict:
    """XGBoost sklearn estimator -> {XGB_KEY: UBJSON bytes, class, params}. Uses save_model so sklearn metadata is kept."""
    fd, tmp = tempfile.mkstemp(suffix=".ubj")
    os.close(fd)
    try:
        model.save_model(tmp)
        raw = Path(tmp).read_bytes()
    finally:
        os.unlink(tmp)
    return {XGB_KEY: raw, "class": type(model).__name__, "params": model.get_params()}


def xgb_from_portable(d: dict):
    import xgboost
    est = getattr(xgboost, d["class"])(**d["params"])
    est.load_model(bytearray(d[XGB_KEY]))
    return est


def dump_bundle(bundle: dict, path) -> None:
    b = dict(bundle)
    if _is_xgb(b.get("model")):
        b["model"] = xgb_to_portable(b["model"])
    joblib.dump(b, path)


def load_bundle(path) -> dict:
    b = joblib.load(path)
    m = b.get("model")
    if isinstance(m, dict) and XGB_KEY in m:
        b["model"] = xgb_from_portable(m)
    return b

"""Exogenous model inputs that are actually AVAILABLE at forecast time. Shared by the API (forecast_service) and the
offline verification (scripts/evaluate_models.py) so the two cannot drift apart.

* Weather: future weather is unknown (no forecast feed) -> same local hour mean over the last WEATHER_DAYS days.
* Occupancy: schedule-driven, and the day type of the target date is known in advance (calendar/timetable) ->
  mean over the last OCC_DAYS days for the same building, local hour and day type (working day vs weekend/holiday).
  An hour-only average (the previous behaviour) gives weekday occupancy on Sundays/holidays; on the simulated test
  set that raised the 24-hour model's RMSE by ~54 % (see docs/ml_audit.md).

All timestamps are naive UTC (as stored in the database)."""
import numpy as np
import pandas as pd

IST = pd.Timedelta(hours=5, minutes=30)
WEATHER_DAYS = 7
OCC_DAYS = 14
WEATHER_COLS = ("temperature", "humidity", "cloud_cover", "irradiance")


def local(ts):
    return pd.to_datetime(ts) + IST


def is_off_day(local_ts, holidays) -> np.ndarray:
    """1 for weekend or listed holiday (local date), else 0. Works on a scalar Timestamp or a Series/Index."""
    lt = pd.to_datetime(local_ts)
    if isinstance(lt, pd.Timestamp):
        return int(lt.day_of_week >= 5 or lt.strftime("%Y-%m-%d") in holidays)
    lt = pd.Series(lt)
    return ((lt.dt.day_of_week >= 5) | lt.dt.strftime("%Y-%m-%d").isin(holidays)).astype(int).to_numpy()


def weather_climatology(w: pd.DataFrame, origin) -> pd.DataFrame:
    """w: columns timestamp + weather columns. Returns mean per local hour over (origin - WEATHER_DAYS, origin]."""
    origin = pd.Timestamp(origin)
    w = w[(pd.to_datetime(w.timestamp) > origin - pd.Timedelta(days=WEATHER_DAYS)) & (pd.to_datetime(w.timestamp) <= origin)]
    cols = [c for c in WEATHER_COLS if c in w]
    return w.assign(h=local(w.timestamp).dt.hour)[["h", *cols]].groupby("h").mean()


class OccupancyProfile:
    """Mean occupancy per (building, day type, local hour) over (origin - OCC_DAYS, origin], with an hour-only fallback."""

    def __init__(self, o: pd.DataFrame, origin, holidays):
        origin = pd.Timestamp(origin)
        ts = pd.to_datetime(o.timestamp)
        o = o[(ts > origin - pd.Timedelta(days=OCC_DAYS)) & (ts <= origin)]
        lt = local(o.timestamp)
        o = o.assign(h=lt.dt.hour.to_numpy(), off=is_off_day(lt, holidays))
        self.by_type = o.groupby(["building_id", "off", "h"]).occupancy.mean()
        self.by_hour = o.groupby(["building_id", "h"]).occupancy.mean()
        self.holidays = holidays

    def at(self, building_id, local_ts) -> float:
        key = (building_id, is_off_day(local_ts, self.holidays), local_ts.hour)
        if key in self.by_type.index:
            return float(self.by_type[key])
        return float(self.by_hour.get((building_id, local_ts.hour), 0.0))

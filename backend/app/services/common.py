import datetime as dt
import pandas as pd
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session
from ..models.tables import EnergyReading, Meter, Building, Zone, Setting, OccupancyRecord, WeatherReading


def data_now(db: Session) -> dt.datetime:
    """The campus 'as-of' time (UTC naive): the MEDIAN over meters of each meter's latest reading.
    Using the global maximum let a single meter (e.g. one IoT/simulator message stamped with the wall clock) move the
    whole campus clock past the end of the historical data, which emptied every dashboard window and broke the solar
    backtest. With the median, the clock only advances once most meters report newer data."""
    latest = sorted(t for t in db.scalars(select(func.max(EnergyReading.timestamp)).group_by(EnergyReading.meter_id)) if t)
    if not latest:
        return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    return latest[(len(latest) - 1) // 2]  # lower median: always an actual reading time


def get_setting(db: Session, key: str, default=None, cast=float):
    s = db.get(Setting, key)
    if not s:
        return default
    try:
        return cast(s.value)
    except Exception:
        return s.value


def building_map(db: Session):
    rows = db.execute(select(Building, Zone.zone_type).join(Zone, Zone.id == Building.zone_id)).all()
    return {b.id: (b, zt) for b, zt in rows}


def hourly_frame(db: Session, start: dt.datetime, end: dt.datetime | None = None) -> pd.DataFrame:
    """Hourly mean power per building from stored readings (UTC)."""
    q = (select(EnergyReading.timestamp, EnergyReading.power_demand_kw, EnergyReading.cooling_load_kw,
                EnergyReading.indoor_temperature, Meter.building_id)
         .join(Meter, Meter.id == EnergyReading.meter_id).where(EnergyReading.timestamp >= start))
    if end:
        q = q.where(EnergyReading.timestamp <= end)
    df = pd.read_sql(q, db.get_bind())
    df["ts"] = pd.to_datetime(df.timestamp).dt.floor("h")
    return (df.groupby(["building_id", "ts"]).agg(y=("power_demand_kw", "mean"), cooling=("cooling_load_kw", "mean"),
                                                   indoor=("indoor_temperature", "mean")).reset_index())


def weather_frame(db, start):
    return pd.read_sql(select(WeatherReading).where(WeatherReading.timestamp >= start), db.get_bind())


def occupancy_frame(db, start):
    return pd.read_sql(select(OccupancyRecord.building_id, OccupancyRecord.timestamp, OccupancyRecord.occupancy,
                              OccupancyRecord.occupancy_basis).where(OccupancyRecord.timestamp >= start), db.get_bind())

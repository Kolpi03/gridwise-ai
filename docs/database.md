# Database

19 tables (`backend/app/models/tables.py`): `users`, `zones`, `buildings`, `building_areas`, `meters`, `energy_readings`,
`weather_readings`, `occupancy_records`, `renewable_assets`, `renewable_readings`, `forecasts`, `anomalies`,
`recommendations`, `optimization_runs`, `energy_tariffs`, `model_versions`, `notifications`, `audit_logs`, `settings`.

## Relationships (foreign keys)
```
zones 1─* buildings 1─* meters 1─* energy_readings
          buildings 1─* building_areas | occupancy_records | renewable_assets 1─* renewable_readings
          buildings 1─* forecasts (building_id NULL = zone/campus/solar aggregate) | anomalies | recommendations (NULL = campus-wide)
users ─ zones (assigned_zone_id for zone managers); users referenced by anomalies.reviewed_by, recommendations.approved_by,
optimization_runs.created_by/approved_by, model_versions.reviewed_by, notifications.user_id, audit_logs.user_id
```

## Integrity and indexes
* Unique: `(meter_id, timestamp)` on readings (duplicate protection for IoT), `(building_id, timestamp, detection_method)` on
  anomalies, `(renewable_asset_id, timestamp)`, `(building_id, timestamp)` on occupancy, `(name, version, task)` on model versions,
  building `code`, `meter_identifier`, user `email`, `recommendations.source_key` (idempotent generation).
* Indexes on reading/forecast/anomaly timestamps, FK columns and `audit_logs.created_at`.
* No hard deletes: buildings/meters/users are deactivated; `building_areas.building_id` is `RESTRICT`.
* All timestamps are naive UTC. JSON columns hold model metrics, optimisation results and evidence.

## Migrations
* `alembic upgrade head` (initial revision `218f175e85c1`). In production `python -m backend.app.bootstrap` runs it; a schema
  created earlier by `create_all` is adopted with `alembic stamp head`.
* In development the API also calls `create_all` at start-up for convenience; production (`ENVIRONMENT=production`) relies on Alembic only.
* Any model change needs a new Alembic revision (`alembic revision --autogenerate -m "..."`) – there is currently only the initial one.
* Plain PostgreSQL 16 (no TimescaleDB hypertables). `energy_readings` grows by 96 rows per meter per day; for real data add
  time-based partitioning/retention and a `(meter_id, timestamp)`-ordered aggregate table.

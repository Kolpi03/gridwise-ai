# IoT integration

No physical hardware has been connected; all devices in the demo are virtual (`data_source=simulated`).

* **Topic:** `gridwise/campus/<zone>/<building>/<meter>`; JSON payload per `backend/app/iot/ingest.py::ReadingIn`
  (`meter_id`, `timestamp` (ISO-8601, UTC), `power_kw`, optional `energy_kwh`, `voltage`, `current`, `source`) plus `device_key` for MQTT.
  HTTP: `POST /api/iot/ingest` with header `X-Device-Key`.
* **Auth:** device key = first 32 hex chars of HMAC-SHA256(`SECRET_KEY`, meter_id), returned once by `POST /api/iot/devices`
  and compared in constant time. Rotating `SECRET_KEY` invalidates every device key. The broker additionally requires
  username/password (`allow_anonymous false`); use TLS outside a lab.
* **Validation pipeline (shared by MQTT and HTTP):** schema → known meter → device key → meter `active` → source label must
  match the registered `data_source` → timestamp > 5 min in the future rejected → > 1 h late = `delayed` → kW outside 0–5000 or
  voltage outside 150–280 V = `suspect` → missing `energy_kwh` = `estimated` (kW × 0.25 h) → duplicate `(meter, timestamp)` ignored
  (also guarded by a unique constraint for races). Bad payloads return a status, never an exception.
* **HTTP status codes:** stored 201, duplicate 200, authentication failure 401, other rejections 422. Only stored readings
  invalidate the analytics cache.
* **Device status:** online ≤ 30 min, stale ≤ 6 h, otherwise offline – measured against the campus as-of time for simulated
  meters and against the wall clock for real meters.
* **Campus clock:** a few meters reporting live data do not move the dashboards' time window; it advances when most meters do (median of per-meter latest readings).
* **Run:** `python iot/mqtt/worker.py` (subscriber; retries the broker connection and survives database errors) and
  `python iot/simulators/simulator.py --mode mqtt|http` (messages are labelled `source=simulated`).
* **Verification status:** the HTTP path is covered by automated tests (`tests/backend/test_api.py`). The MQTT path was not
  re-run in this audit (no broker available here); it shares the same `ingest()` function.
* **ESP32:** design notes only, see `iot/esp32/README.md`. Never connect development boards to mains; use certified meters
  installed by qualified electricians. Equipment control is out of scope.

"""MQTT subscriber: gridwise/campus/<zone>/<building>/<meter> -> ingest(). Run as a separate worker process."""
import json, os, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import paho.mqtt.client as mqtt
from urllib.parse import urlparse
from backend.app.core.config import settings
from backend.app.core.db import SessionLocal
from backend.app.iot.ingest import ingest

TOPIC = "gridwise/campus/#"


def on_message(client, userdata, msg):
    try:
        body = json.loads(msg.payload.decode())
        key = body.pop("device_key", None)
    except Exception:
        print("rejected: not a JSON object", msg.topic); return
    try:
        with SessionLocal() as db:
            print(msg.topic, ingest(db, body, key, settings.SECRET_KEY))
    except Exception as e:  # noqa: BLE001 - a database outage must not kill the subscriber loop
        print("ingest error (message dropped):", msg.topic, type(e).__name__)


def main():
    u = urlparse(settings.MQTT_BROKER_URL)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if settings.MQTT_USERNAME:
        c.username_pw_set(settings.MQTT_USERNAME, settings.MQTT_PASSWORD)
    c.on_connect = lambda cl, ud, f, rc, p=None: cl.subscribe(TOPIC)
    c.on_message = on_message
    c.reconnect_delay_set(min_delay=1, max_delay=60)
    c.connect_async(u.hostname or "localhost", u.port or 1883)
    c.loop_forever(retry_first_connection=True)  # keeps retrying if the broker starts after this worker


if __name__ == "__main__":
    main()

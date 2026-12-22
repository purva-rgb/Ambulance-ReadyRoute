"""Optional MQTT ingest (compose profile `mqtt`): rr/fleet/{vehicle}/gps -> Redis Stream rr:gps_ingest.

Enabled when MQTT_URL is set (e.g. mqtt://mosquitto:1883). The simulated fleet also publishes its GPS
to MQTT in that mode so the full path crew phone -> broker -> ingest -> stream is exercised.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from urllib.parse import urlparse

log = logging.getLogger("readyroute.mqtt")


def start(state):
    url = os.environ.get("MQTT_URL")
    if not url:
        return None
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        log.warning("paho-mqtt not installed; MQTT disabled")
        return None
    u = urlparse(url)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="readyroute-ingest")
    loop = asyncio.get_running_loop()

    def on_message(_c, _u, msg):
        try:
            data = json.loads(msg.payload)
            loop.call_soon_threadsafe(state.bus.publish, "gps_ingest", {"topic": msg.topic, **data})
        except Exception:
            log.warning("bad MQTT payload on %s", msg.topic)

    client.on_message = on_message
    client.connect(u.hostname, u.port or 1883)
    client.subscribe("rr/fleet/+/gps")
    client.loop_start()
    log.info("MQTT ingest connected to %s (rr/fleet/+/gps)", url)

    async def publisher():
        while True:
            await asyncio.sleep(5)
            for v in state.world.vehicles.values():
                if v.status != "idle":
                    client.publish(f"rr/fleet/{v.id}/gps", json.dumps({"vehicle": v.id, "lat": v.lat, "lon": v.lon,
                                                                       "ts": state.world.now_dt.isoformat(),
                                                                       "simulated": True}))
    return asyncio.create_task(publisher())

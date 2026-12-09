"""Room sensors from Zigbee2MQTT: a second source next to the heat pump.

Zigbee2MQTT publishes each device's state as JSON on ``<base>/<friendly name>``,
for example ``zigbee2mqtt/Woonkamer`` with ``{"temperature": 20.8, "humidity": 54}``.
Sensors push a message when a value changes, so this source subscribes and keeps
the latest message per device; the collector reads from that cache at each poll,
just like it reads a Modbus register. A message older than ``max_age_s`` counts as
missing (the sensor dropped off, or its battery is empty).

Read-only: nothing is ever published.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from heatzie.profiles.model import Register

log = logging.getLogger(__name__)

# Topics under the base topic that are not device states.
_SKIP_SUFFIXES = ("/set", "/get", "/availability")


class RoomSource(Protocol):
    name: str

    def connect(self) -> None: ...

    def close(self) -> None: ...

    def value(self, reg: Register) -> float | None:
        """The register's current value, or None when there is no recent message with that field."""
        ...

    def devices(self) -> dict[str, dict[str, Any]]:
        """Devices seen, with their numeric fields and when they last reported."""
        ...

    def status(self) -> str: ...


def number(value: Any) -> float | None:
    """A JSON field as a number: booleans as 1/0, strings and objects as nothing."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return None


class DeviceCache:
    """Latest JSON message per device; shared by the real client and tests."""

    def __init__(self, max_age_s: float, clock: Callable[[], float] = time.time):
        self.max_age_s = max_age_s
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: dict[str, tuple[dict[str, Any], float]] = {}

    def handle(self, base: str, topic: str, payload: bytes) -> bool:
        """Store a message if it is a device state; returns whether it was kept."""
        prefix = base.rstrip("/") + "/"
        if not topic.startswith(prefix):
            return False
        name = topic[len(prefix) :]
        if not name or name.startswith("bridge/") or name.endswith(_SKIP_SUFFIXES):
            return False
        try:
            data = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(data, dict):
            return False
        with self._lock:
            # Zigbee2MQTT may send partial updates: keep fields from earlier messages.
            previous = self._latest.get(name, ({}, 0.0))[0]
            self._latest[name] = ({**previous, **data}, self._clock())
        return True

    def value(self, reg: Register) -> float | None:
        if not reg.device or not reg.key:
            return None
        with self._lock:
            entry = self._latest.get(reg.device)
        if entry is None or self._clock() - entry[1] > self.max_age_s:
            return None
        raw = number(entry[0].get(reg.key))
        return None if raw is None else raw / reg.factor

    def devices(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            items = list(self._latest.items())
        return {
            name: {"keys": sorted(k for k, v in data.items() if number(v) is not None), "seen": int(seen)}
            for name, (data, seen) in sorted(items)
        }


class MqttSource:
    """Subscribes to a Zigbee2MQTT broker in a background thread (paho-mqtt)."""

    name = "zigbee2mqtt"

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        base_topic: str = "zigbee2mqtt",
        max_age_s: float = 7200,
    ):
        import paho.mqtt.client as mqtt  # imported here so the rest works without a broker

        self.host, self.port, self.base = host, port, base_topic.strip("/") or "zigbee2mqtt"
        self.cache = DeviceCache(max_age_s)
        self._state = "verbinden"
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="", clean_session=True)
        if username:
            self._client.username_pw_set(username, password or None)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.reconnect_delay_set(min_delay=5, max_delay=300)
        self._started = False

    def connect(self) -> None:
        if self._started:
            return
        # Asynchronous: the background loop keeps reconnecting, so a broker that is down stops nothing else.
        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()
        self._started = True

    def close(self) -> None:
        if self._started:
            self._client.loop_stop()
            self._client.disconnect()
            self._started = False

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            self._state = f"geweigerd: {reason_code}"
            log.warning("mqtt %s:%s refused the connection: %s", self.host, self.port, reason_code)
            return
        self._state = "verbonden"
        client.subscribe(f"{self.base}/#")
        log.info("mqtt: connected to %s:%s, listening to %s/#", self.host, self.port, self.base)

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        self._state = f"verbinding verbroken: {reason_code}"

    def _on_message(self, _client, _userdata, message) -> None:
        self.cache.handle(self.base, message.topic, message.payload)

    def value(self, reg: Register) -> float | None:
        return self.cache.value(reg)

    def devices(self) -> dict[str, dict[str, Any]]:
        return self.cache.devices()

    def status(self) -> str:
        return self._state

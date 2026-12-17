"""Room sensors over MQTT: a second source next to the heat pump.

Any MQTT source works. Each topic under one of the base topics is a "device",
named by the rest of the topic:

- Zigbee2MQTT: ``zigbee2mqtt/Woonkamer`` with ``{"temperature": 20.8, "humidity": 54}``,
  device ``Woonkamer``, fields ``temperature`` and ``humidity``;
- a plain number, as ESPHome sends it: ``esphome/sensor/woonkamer_temp/state`` with
  ``20.5``, device ``sensor/woonkamer_temp/state``, field ``value``;
- nested JSON, as Tasmota sends it: ``tele/kamer/SENSOR`` with
  ``{"AM2301": {"Temperature": 20.5}}``, field ``AM2301.Temperature``.

Without a base topic everything on the broker is heard, and a device is named by
its whole topic. Sensors push a message when a value changes, so this source
subscribes and keeps the latest message per device; the collector reads from that
cache at each poll, just like it reads a Modbus register. A message older than
``max_age_s`` counts as missing (the sensor dropped off, or its battery is empty).

This source only listens; publishing the collector's own values is
:mod:`heatzie.collector.publish`, whose topic is skipped here.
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

# Topics that are not sensor states: commands, availability, Zigbee2MQTT's own bridge topics, Home Assistant
# discovery and the broker's own statistics.
_SKIP_SUFFIXES = ("/set", "/get", "/availability")
_SKIP_PREFIXES = ("bridge/", "zigbee2mqtt/bridge/", "homeassistant/", "$SYS/")
VALUE = "value"  # the field of a message that is just a number


def base_topics(text: str) -> tuple[str, ...]:
    """'zigbee2mqtt, esphome/' -> ('zigbee2mqtt', 'esphome'); empty: listen to everything."""
    return tuple(dict.fromkeys(t.strip().strip("/") for t in text.replace(";", ",").split(",") if t.strip("/ ")))


def flatten(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Nested JSON objects as dotted fields: {"AM2301": {"Temperature": 20}} -> {"AM2301.Temperature": 20}."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(flatten(value, f"{name}."))
        else:
            out[name] = value
    return out


def parse(payload: bytes) -> dict[str, Any] | None:
    """A message as fields: a JSON object (flattened), or a bare number as the field ``value``."""
    try:
        text = payload.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        try:
            return {VALUE: float(text.replace(",", "."))}
        except ValueError:
            return None
    if isinstance(data, dict):
        return flatten(data)
    return {VALUE: data} if number(data) is not None and not isinstance(data, bool) else None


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

    def __init__(self, max_age_s: float, clock: Callable[[], float] = time.time, skip: tuple[str, ...] = ()):
        self.max_age_s = max_age_s
        # Topics of our own (what the collector publishes): never a sensor, also not when listening to everything
        self._skip_topics = tuple(t.strip("/") + "/" for t in skip if t.strip("/"))
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: dict[str, tuple[dict[str, Any], float]] = {}
        self._stale: set[str] = set()  # devices already reported as silent, so that is logged once

    def handle(self, bases: str | tuple[str, ...], topic: str, payload: bytes) -> bool:
        """Store a message if it is a sensor state; returns whether it was kept. The device is the topic after the
        base topic it falls under, or the whole topic without base topics."""
        bases = base_topics(bases) if isinstance(bases, str) else bases
        if topic.startswith(self._skip_topics):
            return False  # our own messages: not logged, there is one every poll
        name = topic if not bases else None
        for base in bases:
            if topic.startswith(base + "/"):
                name = topic[len(base) + 1 :]
                break
        if not name:
            log.debug("mqtt: %s ignored: not under base topic %s", topic, ", ".join(bases))
            return False
        if name.startswith(_SKIP_PREFIXES) or topic.startswith(_SKIP_PREFIXES[1:]) or name.endswith(_SKIP_SUFFIXES):
            log.debug("mqtt: %s ignored: not a sensor state", topic)
            return False
        data = parse(payload)
        if not data:
            log.debug("mqtt: %s ignored: not JSON or a number: %.80r", topic, payload)
            return False
        with self._lock:
            # Zigbee2MQTT may send partial updates: keep fields from earlier messages.
            known = name in self._latest
            previous = self._latest.get(name, ({}, 0.0))[0]
            self._latest[name] = ({**previous, **data}, self._clock())
            came_back = name in self._stale
            self._stale.discard(name)
        fields = {k: v for k, v in data.items() if number(v) is not None}
        if not known:
            log.info("mqtt: new device %r, numeric fields: %s", name, ", ".join(sorted(fields)) or "none")
        elif came_back:
            log.info("mqtt: %r reports again", name)
        log.debug("mqtt: %s -> %s", topic, fields)
        return True

    def value(self, reg: Register) -> float | None:
        if not reg.device or not reg.key:
            return None
        with self._lock:
            entry = self._latest.get(reg.device)
        if entry is None:
            return None
        age = self._clock() - entry[1]
        if age > self.max_age_s:
            with self._lock:
                new = reg.device not in self._stale
                self._stale.add(reg.device)
            if new:
                log.warning(
                    "mqtt: no message from %r for %.0f min (limit %.0f min): its values count as missing",
                    reg.device,
                    age / 60,
                    self.max_age_s / 60,
                )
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
    """Subscribes to an MQTT broker in a background thread (paho-mqtt), under the base topics or to everything."""

    name = "mqtt"

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        base_topic: str = "zigbee2mqtt",
        max_age_s: float = 7200,
        skip: tuple[str, ...] = (),
    ):
        import paho.mqtt.client as mqtt  # imported here so the rest works without a broker

        self.host, self.port, self.bases = host, port, base_topics(base_topic)
        self.cache = DeviceCache(max_age_s, skip=skip)
        self._state = "verbinden"
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="", clean_session=True)
        self._has_user = bool(username)
        if username:
            self._client.username_pw_set(username, password or None)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.on_subscribe = self._on_subscribe
        self._client.reconnect_delay_set(min_delay=5, max_delay=300)
        self._started = False

    def connect(self) -> None:
        if self._started:
            return
        # Asynchronous: the background loop keeps reconnecting, so a broker that is down stops nothing else.
        log.info(
            "mqtt: connecting to %s:%s%s, base topics: %s",
            self.host,
            self.port,
            " with a user name" if self._has_user else "",
            ", ".join(self.bases) or "none (every topic)",
        )
        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()
        self._started = True

    def close(self) -> None:
        if self._started:
            self._started = False  # before disconnecting: this disconnect is not one to warn about
            self._client.loop_stop()
            self._client.disconnect()
            log.info("mqtt: disconnected from %s:%s", self.host, self.port)

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            self._state = f"geweigerd: {reason_code}"
            log.warning("mqtt %s:%s refused the connection: %s", self.host, self.port, reason_code)
            return
        self._state = "verbonden"
        topics = [f"{b}/#" for b in self.bases] or ["#"]
        for topic in topics:
            client.subscribe(topic)
        log.info("mqtt: connected to %s:%s, listening to %s", self.host, self.port, ", ".join(topics))

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        self._state = f"verbinding verbroken: {reason_code}"
        if self._started:
            log.warning("mqtt: disconnected from %s:%s (%s); reconnecting", self.host, self.port, reason_code)

    def _on_subscribe(self, _client, _userdata, _mid, reason_codes, _properties) -> None:
        for code in reason_codes:
            if code.is_failure:
                log.warning("mqtt: subscription refused by the broker: %s (check the user's ACL)", code)

    def _on_message(self, _client, _userdata, message) -> None:
        self.cache.handle(self.bases, message.topic, message.payload)

    def value(self, reg: Register) -> float | None:
        return self.cache.value(reg)

    def devices(self) -> dict[str, dict[str, Any]]:
        return self.cache.devices()

    def status(self) -> str:
        return self._state

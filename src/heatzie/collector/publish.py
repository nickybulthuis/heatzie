"""Publish every poll's values to MQTT, for Node-RED and the like (optional, ``MQTT_PUBLISH``).

One retained JSON message per poll on ``<topic>/state``, keyed by role (or by the
register id when there is no role, or more than one register shares it)::

    {"ts": 1765960000, "outdoor_temp": 3.2, "degree_minutes": -120,
     "priority": 30, "priority_text": "Verwarming", ...}

Enum registers carry their number and the label as ``<key>_text``. Registers that
were not read this poll (settings are read every ten minutes) keep their last
known value; a register without a value is ``null``. Room sensors that come from
MQTT are left out: they are on the broker already.

``<topic>/status`` is ``online`` while the collector is connected and ``offline``
otherwise (retained, and set by the broker through the last will when the
collector disappears).

This writes to the broker only, never to the heat pump.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Iterable
from typing import Any

from heatzie.profiles.model import Register

log = logging.getLogger(__name__)

ONLINE, OFFLINE = "online", "offline"


def keys(registers: Iterable[Register]) -> dict[str, str]:
    """The JSON key per register id: its role when no other register has that role, else its id."""
    registers = [r for r in registers if not r.is_mqtt]
    roles = Counter(r.role for r in registers if r.role)
    return {r.id: r.role if r.role and roles[r.role] == 1 else r.id for r in registers}


def state_payload(registers: Iterable[Register], values: dict[str, float | None], ts: int) -> dict[str, Any]:
    """The message for one poll: the values of ``registers`` that ``values`` has, by key, with enum labels."""
    registers = [r for r in registers if not r.is_mqtt]
    names = keys(registers)
    out: dict[str, Any] = {"ts": ts}
    for reg in registers:
        if reg.id not in values:
            continue
        value = values[reg.id]
        key = names[reg.id]
        if value is not None and reg.enum is not None and float(value).is_integer():
            out[key] = int(value)
            out[f"{key}_text"] = reg.enum.get(int(value), f"onbekend ({value:g})")
        else:
            out[key] = value
    return out


class MqttPublisher:
    """A connection of its own to the broker (paho-mqtt, background thread) that publishes the state."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        topic: str = "heatzie",
    ):
        import paho.mqtt.client as mqtt  # imported here so the rest works without paho

        self.host, self.port, self.topic = host, port, topic.strip("/")
        self.status_topic = f"{self.topic}/status"
        self.state_topic = f"{self.topic}/state"
        self._last: dict[str, float | None] = {}  # last known value per register id
        self._connected = False
        self._started = False
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="", clean_session=True)
        if username:
            self._client.username_pw_set(username, password or None)
        self._client.will_set(self.status_topic, OFFLINE, qos=1, retain=True)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.reconnect_delay_set(min_delay=5, max_delay=300)

    def connect(self) -> None:
        if self._started:
            return
        log.info("mqtt publish: connecting to %s:%s, topic %s/#", self.host, self.port, self.topic)
        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()
        self._started = True

    def close(self) -> None:
        if not self._started:
            return
        self._started = False
        if self._connected:
            self._client.publish(self.status_topic, OFFLINE, qos=1, retain=True).wait_for_publish(timeout=2)
        self._client.disconnect()
        self._client.loop_stop()
        log.info("mqtt publish: disconnected from %s:%s", self.host, self.port)

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            log.warning("mqtt publish: %s:%s refused the connection: %s", self.host, self.port, reason_code)
            return
        self._connected = True
        client.publish(self.status_topic, ONLINE, qos=1, retain=True)
        log.info("mqtt publish: connected to %s:%s, publishing to %s", self.host, self.port, self.state_topic)

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        was = self._connected
        self._connected = False
        if self._started and was:
            log.warning("mqtt publish: disconnected from %s:%s (%s); reconnecting", self.host, self.port, reason_code)

    def publish(self, registers: Iterable[Register], values: dict[str, float | None], ts: int) -> bool:
        """Publish one poll; registers missing from ``values`` keep their last known value. False when offline."""
        registers = list(registers)
        self._last.update(values)
        payload = state_payload(registers, self._last, ts)
        if not self._connected:
            log.debug("mqtt publish: not connected, poll at %d not published", ts)
            return False
        self._client.publish(self.state_topic, json.dumps(payload, ensure_ascii=False), qos=0, retain=True)
        log.debug("mqtt publish: %s with %d values", self.state_topic, len(payload) - 1)
        return True

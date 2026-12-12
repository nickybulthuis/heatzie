"""External kWh meter: a HomeWizard kWh meter (or energy socket) over its local HTTP API.

The meter's registers are device/key registers like the room sensors, with device ``homewizard`` and the key the
field in the meter's JSON (``active_power_w``, ``total_power_import_kwh``). ``Sources`` puts the meter next to the
room sensors, so the collector reads both the same way, also while the heat pump cannot be reached.

The local API (v1) has to be switched on for the meter in the HomeWizard Energy app ("Local API").
One request per poll: the answer is kept for a few seconds so every register of the meter shares it.
Read-only, plain HTTP on the LAN, no account.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from heatzie.collector.mqtt import RoomSource, number
from heatzie.profiles.model import METER_DEVICE, Register

log = logging.getLogger(__name__)

METER_PROFILE = "homewizard/kwh_meter"
CACHE_S = 5.0


class HomeWizardMeter:
    name = "homewizard"

    def __init__(
        self,
        host: str,
        timeout: float = 3.0,
        fetch: Callable[[str, float], bytes] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.host = host.strip().removeprefix("http://").rstrip("/")
        self.timeout = timeout
        self._fetch = fetch or _http_get
        self._clock = clock
        self._data: dict[str, Any] | None = None
        self._at = -CACHE_S
        self._error: str | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}/api/v1/data"

    def data(self) -> dict[str, Any] | None:
        """The meter's latest answer; None while it cannot be reached."""
        now = self._clock()
        if now - self._at < CACHE_S:
            return self._data
        self._at = now
        try:
            payload = json.loads(self._fetch(self.url, self.timeout))
            if not isinstance(payload, dict):
                raise ValueError("answer is not a JSON object")
        except (OSError, ValueError) as exc:
            if self._error is None:
                log.warning("kWh meter %s: %s", self.host, exc)
            self._error, self._data = str(exc), None
            return None
        if self._error is not None:
            log.info("kWh meter %s answers again", self.host)
        self._error, self._data = None, payload
        return payload

    def value(self, key: str) -> float | None:
        data = self.data()
        if data is None:
            return None
        if key == "total_power_import_kwh" and key not in data:
            # Older firmware only has the tariff registers.
            parts = [number(v) for k, v in data.items() if k.startswith("total_power_import_t") and k.endswith("_kwh")]
            parts = [p for p in parts if p is not None]
            return sum(parts) if parts else None
        return number(data.get(key))

    def status(self) -> str:
        if self._error:
            return f"error: {self._error}"
        return "ok" if self._data is not None else "connecting"

    def close(self) -> None:
        pass


def _http_get(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # a LAN address the user entered
        return response.read()


class Sources:
    """Room sensors and the kWh meter behind one ``RoomSource``: each register goes to the source of its device."""

    def __init__(self, rooms: RoomSource | None, meter: HomeWizardMeter | Any | None):
        self.rooms = rooms
        self.meter = meter
        self.name = rooms.name if rooms is not None else "kWh meter"

    def connect(self) -> None:
        if self.rooms is not None:
            self.rooms.connect()

    def close(self) -> None:
        if self.rooms is not None:
            self.rooms.close()
        if self.meter is not None:
            self.meter.close()

    def value(self, reg: Register) -> float | None:
        if reg.device == METER_DEVICE:
            return self.meter.value(reg.key) if self.meter is not None and reg.key else None
        return self.rooms.value(reg) if self.rooms is not None else None

    def devices(self) -> dict[str, dict[str, Any]]:
        return self.rooms.devices() if self.rooms is not None else {}

    def status(self) -> str:
        return self.rooms.status() if self.rooms is not None else ""

    def meter_status(self) -> str | None:
        return self.meter.status() if self.meter is not None else None

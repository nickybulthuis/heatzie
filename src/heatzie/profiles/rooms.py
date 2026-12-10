"""Room sensors picked on the settings page, written as a user profile.

The page lists the MQTT devices (topics) the collector has seen; the user gives
each a room and chooses which field holds the temperature and which the humidity.
That choice becomes ``profiles/user/zigbee2mqtt.yaml`` (the name stays for
existing setups), an ordinary profile with MQTT registers, so it merges,
validates and can be edited by hand like any other override.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml

from heatzie.profiles.model import MergedProfile

ROOMS_FILE = "zigbee2mqtt.yaml"
PROFILE_ID = "user/zigbee2mqtt"
TEMPERATURE, HUMIDITY = "temperature", "humidity"  # Zigbee2MQTT field names, the defaults


@dataclass(frozen=True)
class RoomSensor:
    device: str  # friendly name in Zigbee2MQTT, or the topic after the base topic
    room: str
    temperature: str | bool | None = TEMPERATURE  # the field with the temperature; None: not recorded
    humidity: str | bool | None = HUMIDITY

    def __post_init__(self) -> None:
        # True / False as before fields could be chosen: the Zigbee2MQTT field, or nothing.
        for name, default in (("temperature", TEMPERATURE), ("humidity", HUMIDITY)):
            value = getattr(self, name)
            if isinstance(value, bool):
                object.__setattr__(self, name, default if value else None)
            elif isinstance(value, str) and not value.strip():
                object.__setattr__(self, name, None)


def guess_field(keys: list[str], kind: str, device: str = "") -> str | None:
    """The field that most likely holds a temperature (``kind`` TEMPERATURE) or humidity: the Zigbee2MQTT name, a
    field that looks like it (Temperature, AM2301.Temperature, tC, rh), or a bare ``value`` of a topic named so."""
    exact = TEMPERATURE if kind == TEMPERATURE else HUMIDITY
    if exact in keys:
        return exact
    words = ("temp", "tc") if kind == TEMPERATURE else ("hum", "rh", "vocht")
    skip = ("unit", "calibration", "offset", "min", "max")
    for key in keys:
        last = key.lower().rsplit(".", 1)[-1]
        if any(last.startswith(w) or last == w for w in words) and not any(x in last for x in skip):
            return key
    if keys == ["value"] and any(w in device.lower() for w in (*words, "temperatuur")):
        return "value"
    return None


def slug(text: str) -> str:
    """'Kamer Jan (boven)' -> 'kamer_jan_boven': usable in a register id."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_") or "sensor"


def rooms_yaml(sensors: list[RoomSensor]) -> str:
    """The user profile for these sensors, in order: the first room with a temperature is the main room."""
    registers: list[dict[str, object]] = []
    ids: set[str] = set()
    rooms_seen: dict[str, int] = {}
    for sensor in sensors:
        room = sensor.room.strip() or sensor.device
        base = f"room_{slug(room)}"
        rooms_seen[base] = rooms_seen.get(base, 0) + 1
        if rooms_seen[base] > 1:  # a second sensor in the same room
            base = f"{base}_{slug(sensor.device)}"
        for key, kind, role, unit, what in (
            (sensor.temperature, "temp", "room_temp", "°C", "temperatuur"),
            (sensor.humidity, "humidity", "room_humidity", "%", "luchtvochtigheid"),
        ):
            if not key:
                continue
            rid = f"{base}_{kind}"
            while rid in ids:
                rid += "_2"
            ids.add(rid)
            registers.append(
                {
                    "id": rid,
                    "name": f"{room} {what}",
                    "device": sensor.device,
                    "key": key,
                    "room": room,
                    "unit": unit,
                    "group": "rooms",
                    "role": role,
                }
            )
    header = (
        "# Room sensors over MQTT, written by the Instellingen page of HeatZIE.\n"
        "# You may edit this file; the page overwrites it when you save there again.\n"
    )
    body = {"profile": {"id": PROFILE_ID, "name": "Kamersensoren (MQTT)"}, "registers": registers}
    return header + yaml.safe_dump(body, allow_unicode=True, sort_keys=False)


def current_sensors(profile: MergedProfile) -> list[RoomSensor]:
    """The room sensors in the merged profile, in profile order."""
    found: dict[str, dict[str, object]] = {}
    for reg in profile.mqtt_registers:
        if reg.device is None or reg.role not in ("room_temp", "room_humidity"):
            continue
        entry = found.setdefault(reg.device, {"room": reg.room or reg.device, TEMPERATURE: None, HUMIDITY: None})
        entry[TEMPERATURE if reg.role == "room_temp" else HUMIDITY] = reg.key
    return [RoomSensor(device, str(e["room"]), e[TEMPERATURE], e[HUMIDITY]) for device, e in found.items()]


def rooms_path(profile_dir: Path) -> Path:
    return profile_dir / "user" / ROOMS_FILE

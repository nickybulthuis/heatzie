"""Room sensors picked on the settings page, written as a user profile.

The page lists the Zigbee2MQTT devices the collector has seen; the user gives
each a room and ticks temperature and/or humidity. That choice becomes
``profiles/user/zigbee2mqtt.yaml``, an ordinary profile with MQTT registers, so
it merges, validates and can be edited by hand like any other override.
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
TEMPERATURE, HUMIDITY = "temperature", "humidity"  # Zigbee2MQTT field names


@dataclass(frozen=True)
class RoomSensor:
    device: str  # friendly name in Zigbee2MQTT
    room: str
    temperature: bool = True
    humidity: bool = True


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
        for wanted, key, role, unit, what in (
            (sensor.temperature, TEMPERATURE, "room_temp", "°C", "temperatuur"),
            (sensor.humidity, HUMIDITY, "room_humidity", "%", "luchtvochtigheid"),
        ):
            if not wanted:
                continue
            rid = f"{base}_{'temp' if key == TEMPERATURE else 'humidity'}"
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
        "# Room sensors from Zigbee2MQTT, written by the Instellingen page of HeatZIE.\n"
        "# You may edit this file; the page overwrites it when you save there again.\n"
    )
    body = {"profile": {"id": PROFILE_ID, "name": "Kamersensoren (Zigbee2MQTT)"}, "registers": registers}
    return header + yaml.safe_dump(body, allow_unicode=True, sort_keys=False)


def current_sensors(profile: MergedProfile) -> list[RoomSensor]:
    """The room sensors in the merged profile, in profile order."""
    found: dict[str, dict[str, object]] = {}
    for reg in profile.mqtt_registers:
        if reg.device is None or reg.role not in ("room_temp", "room_humidity"):
            continue
        entry = found.setdefault(reg.device, {"room": reg.room or reg.device, TEMPERATURE: False, HUMIDITY: False})
        entry[TEMPERATURE if reg.role == "room_temp" else HUMIDITY] = True
    return [RoomSensor(device, str(e["room"]), bool(e[TEMPERATURE]), bool(e[HUMIDITY])) for device, e in found.items()]


def rooms_path(profile_dir: Path) -> Path:
    return profile_dir / "user" / ROOMS_FILE

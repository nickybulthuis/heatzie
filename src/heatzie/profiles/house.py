"""The house: floors, the rooms on them, and the sensor in each room.

Edited on the Instellingen page and stored as ``house.json`` in the data
directory. A floor has a name and a level (0 = ground floor, 1 = first floor,
-1 = basement); a room lies on a floor and may have one Zigbee2MQTT sensor.
The sensor profile ``profiles/user/zigbee2mqtt.yaml`` is generated from the
rooms that have a sensor, so the house is the one place to arrange rooms.

Without ``house.json`` (sensors set up before floors existed, or by hand in a
profile) every room with a sensor lies on one floor, "Begane grond".
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from heatzie.profiles.model import MergedProfile
from heatzie.profiles.rooms import RoomSensor, current_sensors

HOUSE_FILE = "house.json"
GROUND = "Begane grond"

# Kind of room -> comfortable temperature range (°C), or None for rooms that are usually not heated.
# The tile on the Kamers page is blue below the range, green inside it and orange above it.
KINDS: dict[str, tuple[float, float] | None] = {
    "woonkamer": (19.5, 22.0),
    "eetkamer": (19.5, 22.0),
    "keuken": (18.0, 21.0),
    "hal": (16.0, 20.0),
    "overloop": (16.0, 20.0),
    "slaapkamer": (15.5, 19.0),
    "kinderkamer": (17.0, 20.0),
    "werkkamer": (19.0, 21.5),
    "badkamer": (20.0, 23.0),
    "toilet": (16.0, 20.0),
    "washok": (15.0, 20.0),
    "garage": None,
    "zolder": None,
    "kelder": None,
    "overig": (18.0, 22.0),
}


def guess_kind(name: str) -> str:
    """'Slaapkamer Jan' -> 'slaapkamer': the kind a room name starts with or contains, else 'overig'."""
    lower = name.lower()
    for kind in sorted(KINDS, key=len, reverse=True):  # "kinderkamer" before "kamer"-like shorter kinds
        if kind != "overig" and kind in lower:
            return kind
    return "overig"


@dataclass(frozen=True)
class Floor:
    name: str
    level: int = 0


@dataclass(frozen=True)
class Room:
    name: str
    floor: str
    device: str | None = None  # Zigbee2MQTT friendly name; None: a room without a sensor
    temperature: bool = True
    humidity: bool = True
    main: bool = False  # the main room: its temperature is also used on the Stooklijn page
    kind: str = ""  # one of KINDS; empty: guessed from the name
    width: float = 1.0  # share of its floor's width in the drawing, relative to the other rooms on that floor

    @property
    def room_kind(self) -> str:
        return self.kind if self.kind in KINDS else guess_kind(self.name)

    @property
    def comfort(self) -> tuple[float, float] | None:
        return KINDS[self.room_kind]


@dataclass(frozen=True)
class House:
    floors: tuple[Floor, ...] = ()
    rooms: tuple[Room, ...] = field(default_factory=tuple)

    def problems(self) -> list[str]:
        """What is wrong with the house, in Dutch for the settings page; empty when it is fine."""
        errors: list[str] = []
        if not self.floors:
            errors.append("Maak minstens één verdieping.")
        names = [f.name.strip() for f in self.floors]
        if any(not n for n in names):
            errors.append("Elke verdieping heeft een naam nodig.")
        for dup in sorted({n for n in names if n and names.count(n) > 1}):
            errors.append(f"De verdieping '{dup}' staat er meer dan eens in.")
        levels = [f.level for f in self.floors]
        for dup in sorted({lv for lv in levels if levels.count(lv) > 1}):
            errors.append(f"Twee verdiepingen hebben niveau {dup}.")
        rooms = [r.name.strip() for r in self.rooms]
        if any(not n for n in rooms):
            errors.append("Elke kamer heeft een naam nodig.")
        for dup in sorted({n for n in rooms if n and rooms.count(n) > 1}):
            errors.append(f"De kamer '{dup}' staat er meer dan eens in.")
        for room in self.rooms:
            if room.floor not in names:
                errors.append(f"De kamer '{room.name}' ligt op een verdieping die niet bestaat ('{room.floor}').")
        devices = [r.device for r in self.rooms if r.device]
        for dup in sorted({d for d in devices if devices.count(d) > 1}):
            errors.append(f"De sensor '{dup}' hangt in meer dan één kamer.")
        if sum(r.main for r in self.rooms) > 1:
            errors.append("Kies hoogstens één hoofdkamer.")
        return errors

    def floors_top_down(self) -> list[Floor]:
        return sorted(self.floors, key=lambda f: -f.level)

    def rooms_on(self, floor: Floor) -> list[Room]:
        return [r for r in self.rooms if r.floor == floor.name]

    def ordered_rooms(self) -> list[Room]:
        """The main room first (or else the first room with a temperature), then floor by floor, bottom up."""
        level = {f.name: f.level for f in self.floors}
        ordered = sorted(self.rooms, key=lambda r: level.get(r.floor, 0))  # stable: keeps order within a floor
        main = next((r for r in ordered if r.main), None)
        return [main, *(r for r in ordered if r is not main)] if main else ordered

    def sensors(self) -> list[RoomSensor]:
        """The rooms with a sensor, as the sensor profile is written: the main room first."""
        return [
            RoomSensor(r.device, r.name, r.temperature, r.humidity)
            for r in self.ordered_rooms()
            if r.device and (r.temperature or r.humidity)
        ]

    def floor_of(self, room: str) -> Floor | None:
        floor = next((r.floor for r in self.rooms if r.name == room), None)
        return next((f for f in self.floors if f.name == floor), None)

    def to_json(self) -> str:
        return (
            json.dumps(
                {"floors": [asdict(f) for f in self.floors], "rooms": [asdict(r) for r in self.rooms]},
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )

    @classmethod
    def from_json(cls, text: str) -> House:
        data = json.loads(text)
        floors = tuple(Floor(str(f["name"]), int(f.get("level", 0))) for f in data.get("floors") or [])
        rooms = tuple(
            Room(
                str(r["name"]),
                str(r["floor"]),
                r.get("device") or None,
                bool(r.get("temperature", True)),
                bool(r.get("humidity", True)),
                bool(r.get("main", False)),
                str(r.get("kind") or ""),
                _width(r.get("width")),
            )
            for r in data.get("rooms") or []
        )
        return cls(floors, rooms)


def _width(value: object) -> float:
    try:
        return float(value) if value is not None else 1.0
    except (TypeError, ValueError):
        return 1.0


# The simulator's house, matching profiles/zigbee2mqtt/example_rooms.yaml: three floors, rooms with and without a
# sensor.
EXAMPLE_HOUSE = House(
    floors=(Floor(GROUND, 0), Floor("Eerste verdieping", 1), Floor("Zolder", 2)),
    rooms=(
        Room("Woonkamer", GROUND, "Woonkamer", main=True, kind="woonkamer", width=2.0),
        Room("Keuken", GROUND, kind="keuken"),
        Room("Hal", GROUND, kind="hal", width=0.7),
        Room("Slaapkamer", "Eerste verdieping", "Slaapkamer", kind="slaapkamer", width=1.4),
        Room("Badkamer", "Eerste verdieping", "Badkamer", kind="badkamer"),
        Room("Overloop", "Eerste verdieping", kind="overloop", width=0.7),
        Room("Werkkamer", "Zolder", kind="werkkamer"),
    ),
)


def house_path(data_dir: Path) -> Path:
    return data_dir / HOUSE_FILE


def load_house(data_dir: Path) -> House | None:
    """The saved house, or None when there is none (or it cannot be read)."""
    try:
        return House.from_json(house_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_house(data_dir: Path, house: House) -> None:
    """Write atomically, so the UI never reads half a file."""
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = house_path(data_dir).with_suffix(".tmp")
    tmp.write_text(house.to_json(), encoding="utf-8")
    tmp.replace(house_path(data_dir))


def house_from_sensors(sensors: list[RoomSensor]) -> House:
    """One floor with a room per sensor: for sensors set up before there were floors. The first is the main room."""
    rooms: list[Room] = []
    for s in sensors:
        if any(r.name == s.room for r in rooms):  # a second sensor in the same room: keep the first
            continue
        rooms.append(Room(s.room, GROUND, s.device, s.temperature, s.humidity, main=not rooms))
    return House((Floor(GROUND, 0),), tuple(rooms))


def effective_house(data_dir: Path, profile: MergedProfile, simulate: bool = False) -> House:
    """The house to show: the saved one, the simulator's example, or one floor built from the sensor profile.

    Rooms with a sensor in the profile that the saved house does not know (a profile edited by hand)
    are added to the lowest floor, so no sensor goes missing from the page."""
    sensors = current_sensors(profile)
    house = load_house(data_dir)
    if house is None:
        example_devices = {r.device for r in EXAMPLE_HOUSE.rooms if r.device}
        if simulate and {s.device for s in sensors} == example_devices:
            return EXAMPLE_HOUSE
        return house_from_sensors(sensors)
    known = {r.device for r in house.rooms if r.device}
    extra = [s for s in sensors if s.device not in known and not any(r.name == s.room for r in house.rooms)]
    if not extra or not house.floors:
        return house
    lowest = min(house.floors, key=lambda f: f.level).name
    added = tuple(Room(s.room, lowest, s.device, s.temperature, s.humidity) for s in extra)
    return House(house.floors, house.rooms + added)

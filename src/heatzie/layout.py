"""Where each room is: its floor and its group (front or back, north or south, a wing, ...).

Set on the Instellingen page: the floors (top to bottom) and the groups are
lists you fill in yourself, and every room gets one of each next to its
sensor; rooms without a sensor can be added so the house looks complete.
Every room can also say how it is heated (underfloor, radiator, convector with
or without a fan) and what kind of room it is (living, bedroom, bathroom), which sets
the temperatures it is coloured by. Stored in ``<data dir>/layout.json``. The Huis page uses it to draw the
house (floors stacked, groups side by side) with the mean per floor and group.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

LAYOUT_FILE = "layout.json"
GROUND = "Begane grond"
# Defaults until you set your own; floors top to bottom.
FLOORS = ("Zolder", "Tweede verdieping", "Eerste verdieping", GROUND, "Kelder")
GROUPS = ("Voorzijde", "Achterzijde")
OLD_SIDES = {"voor": "Voorzijde", "achter": "Achterzijde"}  # layout.json from before groups were free
# How a room is heated: stored key -> label. The Huis drawing has a symbol for each.
HEATING = {
    "vloer": "Vloerverwarming",
    "radiator": "Radiator",
    "convector": "Convector met ventilator",
    "convector_zonder": "Convector zonder ventilator",
}


# What a room is used for: stored key -> label. Each kind has its own comfortable temperatures on Huis;
# a room without a kind counts as living space.
KINDS = {
    "woon": "Woonruimte",
    "slaap": "Slaapkamer",
    "bad": "Badkamer",
}
LIVING = "woon"


def _key(value: object, options: dict[str, str]) -> str | None:
    text = str(value).strip() if value else ""
    if text in options:
        return text
    return next((k for k, label in options.items() if label.lower() == text.lower()), None)


def heating_key(value: object) -> str | None:
    """A heating type from its key or its label; None for anything else."""
    return _key(value, HEATING)


def kind_key(value: object) -> str | None:
    """A kind of room from its key or its label; None for anything else."""
    return _key(value, KINDS)


@dataclass(frozen=True)
class Place:
    floor: str | None = None
    group: str | None = None
    heating: str | None = None  # a key of HEATING
    kind: str | None = None  # a key of KINDS; None is living space


def _names(raw: object, default: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return default
    return tuple(dict.fromkeys(str(n).strip() for n in raw if str(n).strip()))


@dataclass(frozen=True)
class Layout:
    places: dict[str, Place] = field(default_factory=dict)  # room name -> where it is
    extra: tuple[str, ...] = ()  # rooms without a sensor, shown for completeness
    floors: tuple[str, ...] = FLOORS  # top to bottom
    groups: tuple[str, ...] = GROUPS  # as columns, left to right

    def place(self, room: str) -> Place:
        return self.places.get(room, Place())

    @property
    def configured(self) -> bool:
        return any(p.floor or p.group for p in self.places.values())

    def floor_order(self) -> list[str]:
        """The floors in use, top to bottom: the listed ones, then any a room names that is no longer listed."""
        used = [p.floor for p in self.places.values() if p.floor]
        return [*self.floors, *dict.fromkeys(f for f in used if f not in self.floors)]

    def group_order(self) -> list[str]:
        used = [p.group for p in self.places.values() if p.group]
        return [*self.groups, *dict.fromkeys(g for g in used if g not in self.groups)]

    def to_json(self) -> dict[str, object]:
        return {
            "floors": list(self.floors),
            "groups": list(self.groups),
            "rooms": {
                name: {
                    k: v
                    for k, v in (("floor", p.floor), ("group", p.group), ("heating", p.heating), ("kind", p.kind))
                    if v
                }
                for name, p in self.places.items()
                if p.floor or p.group or p.heating or p.kind or name in self.extra
            },
            "extra": list(self.extra),
        }

    @classmethod
    def from_json(cls, raw: object) -> Layout:
        if not isinstance(raw, dict):
            return cls()
        places: dict[str, Place] = {}
        rooms = raw.get("rooms")
        for name, p in rooms.items() if isinstance(rooms, dict) else ():
            if not isinstance(p, dict):
                continue
            floor = str(p["floor"]).strip() if p.get("floor") else None
            group = p.get("group") or OLD_SIDES.get(str(p.get("side")))
            places[str(name)] = Place(
                floor or None,
                str(group).strip() if group else None,
                heating_key(p.get("heating")),
                kind_key(p.get("kind")),
            )
        return cls(
            places,
            _names(raw.get("extra"), ()),
            _names(raw.get("floors"), FLOORS),
            _names(raw.get("groups"), GROUPS),
        )


# The simulator's rooms (profiles/zigbee2mqtt/example_rooms.yaml), placed, with two rooms without a sensor.
EXAMPLE = Layout(
    {
        "Woonkamer": Place(GROUND, "Achterzijde", "vloer", "woon"),
        "Keuken": Place(GROUND, "Voorzijde", "convector", "woon"),
        "Slaapkamer": Place("Eerste verdieping", "Voorzijde", "radiator", "slaap"),
        "Badkamer": Place("Eerste verdieping", "Achterzijde", "radiator", "bad"),
        "Zolder": Place("Zolder", None),
    },
    ("Keuken", "Zolder"),
    ("Zolder", "Eerste verdieping", GROUND),
)


def layout_path(data_dir: Path) -> Path:
    return data_dir / LAYOUT_FILE


def load_layout(data_dir: Path) -> Layout | None:
    """The saved layout; None when there is none (or it cannot be read)."""
    path = layout_path(data_dir)
    try:
        return Layout.from_json(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("cannot read %s: %s", path, exc)
        return None


def save_layout(data_dir: Path, layout: Layout) -> None:
    path = layout_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(layout.to_json(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def effective_layout(data_dir: Path, simulate: bool) -> Layout:
    """The saved layout, or the example one for the simulator, or an empty one."""
    saved = load_layout(data_dir)
    if saved is not None:
        return saved
    return EXAMPLE if simulate else Layout()


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def floor_means(temps: dict[str, float | None], layout: Layout) -> dict[str, float]:
    """Mean temperature per floor (top to bottom) over the rooms with a recent temperature."""
    out = {}
    for floor in layout.floor_order():
        m = mean([t for room, t in temps.items() if t is not None and layout.place(room).floor == floor])
        if m is not None:
            out[floor] = m
    return out

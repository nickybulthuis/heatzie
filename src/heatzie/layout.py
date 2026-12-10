"""Where each room is: its floor and whether it is at the front or the back.

Set on the Instellingen page next to the room sensors and stored in
``<data dir>/layout.json``; rooms without a sensor can be added so the house
looks complete. The Kamers page uses it to show the house as a grid (floors as
rows, front and back as columns) and to compare floors and sides.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

LAYOUT_FILE = "layout.json"
# Top to bottom, as shown.
FLOORS = ("Zolder", "Derde verdieping", "Tweede verdieping", "Eerste verdieping", "Begane grond", "Kelder")
GROUND = "Begane grond"
FRONT, BACK = "voor", "achter"
SIDES = (FRONT, BACK)


@dataclass(frozen=True)
class Place:
    floor: str | None = None  # one of FLOORS
    side: str | None = None  # FRONT or BACK


@dataclass(frozen=True)
class Layout:
    places: dict[str, Place] = field(default_factory=dict)  # room name -> where it is
    extra: tuple[str, ...] = ()  # rooms without a sensor, shown for completeness

    def place(self, room: str) -> Place:
        return self.places.get(room, Place())

    @property
    def configured(self) -> bool:
        return any(p.floor or p.side for p in self.places.values())

    def to_json(self) -> dict[str, object]:
        return {
            "rooms": {
                name: {k: v for k, v in (("floor", p.floor), ("side", p.side)) if v}
                for name, p in self.places.items()
                if p.floor or p.side or name in self.extra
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
            floor = p.get("floor") if p.get("floor") in FLOORS else None
            side = p.get("side") if p.get("side") in SIDES else None
            places[str(name)] = Place(floor, side)
        extra = raw.get("extra")
        names = tuple(dict.fromkeys(str(n) for n in extra if str(n).strip())) if isinstance(extra, list) else ()
        return cls(places, names)


# The simulator's rooms (profiles/zigbee2mqtt/example_rooms.yaml), placed, with two rooms without a sensor.
EXAMPLE = Layout(
    {
        "Woonkamer": Place(GROUND, BACK),
        "Keuken": Place(GROUND, FRONT),
        "Slaapkamer": Place("Eerste verdieping", FRONT),
        "Badkamer": Place("Eerste verdieping", BACK),
        "Zolder": Place("Zolder", None),
    },
    ("Keuken", "Zolder"),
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
    for floor in FLOORS:
        m = mean([t for room, t in temps.items() if t is not None and layout.place(room).floor == floor])
        if m is not None:
            out[floor] = m
    return out


def side_means(temps: dict[str, float | None], layout: Layout) -> dict[str, float]:
    out = {}
    for side in SIDES:
        m = mean([t for room, t in temps.items() if t is not None and layout.place(room).side == side])
        if m is not None:
            out[side] = m
    return out


def comparisons(temps: dict[str, float | None], layout: Layout) -> list[tuple[str, float]]:
    """(what, difference in °C) for every floor against the reference floor (the ground floor, or else the
    lowest floor with a value), then the front against the back."""
    floors = floor_means(temps, layout)
    out: list[tuple[str, float]] = []
    if len(floors) > 1:
        ref = GROUND if GROUND in floors else list(floors)[-1]
        out += [(f"{floor} t.o.v. {ref.lower()}", t - floors[ref]) for floor, t in floors.items() if floor != ref]
    sides = side_means(temps, layout)
    if len(sides) == 2:
        out.append(("Voorzijde t.o.v. achterzijde", sides[FRONT] - sides[BACK]))
    return out


def difference_text(diff: float) -> str:
    if abs(diff) < 0.25:
        return "even warm"
    return f"{abs(diff):.1f} °C {'warmer' if diff > 0 else 'kouder'}".replace(".", ",")

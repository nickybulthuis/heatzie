"""House schematic: the rooms with temperature and humidity, and the heat pump that heats them.

An SVG drawing for the Kamers page: a house built from its floors, top floor
under the roof, with one tile per room coloured by how its temperature compares
with what suits that kind of room. Floors below ground (level < 0) lie under
the ground line. The outdoor unit stands beside the house; supply and return
run along the ground floor and rise through the house. Flow is animated while
the compressor heats. Values
come in through a ``RoomView`` per room and the same ``Source`` protocol as the
installation schematic, so missing values show "–".
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from heatzie.ui.schematic import INK, LINE, MONO, MUTED, PRIO_HW, RETURN, SANS, SUPPLY, Source, _pipe, _t

WIDTH = 940
COLS = 4  # tiles per row on a floor; more rooms wrap to a second row
TILE_H = 96
GAP = 10
FLOOR_PAD = 26  # room above the tiles for the floor's name
HOUSE_X, HOUSE_W = 300, 620
ROOF_H = 80
TOP = 30
UNIT_W, UNIT_H = 130, 100

HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark

COLD, COOL, GOOD, WARM, HOT, NEUTRAL, NONE = "#a5d8ff", "#d0ebff", "#d3f9d8", "#ffe8cc", "#ffc9c9", "#f8f0fc", "#f1f3f5"


@dataclass(frozen=True)
class RoomView:
    name: str
    temp: float | None
    temp_text: str  # "" when the room has no temperature sensor, "–" when it has no recent value
    humidity: float | None
    humidity_text: str  # "" when the room has no humidity sensor, "–" when it has no recent value
    main: bool = False
    comfort: tuple[float, float] | None = (19.0, 22.0)  # None: a room that is usually not heated


@dataclass(frozen=True)
class FloorView:
    name: str
    level: int
    rooms: tuple[RoomView, ...]


def temp_fill(temp: float | None, comfort: tuple[float, float] | None = (19.0, 22.0)) -> str:
    """Tile colour: blue below the room's comfortable range, green inside it, orange to red above it.

    Rooms that are usually not heated (garage, attic) get one neutral colour."""
    if temp is None:
        return NONE
    if comfort is None:
        return NEUTRAL
    low, high = comfort
    if temp < low - 2:
        return COLD
    if temp < low:
        return COOL
    if temp <= high:
        return GOOD
    if temp <= high + 2:
        return WARM
    return HOT


def humidity_note(humidity: float | None) -> str:
    if humidity is None:
        return ""
    if humidity > HUMID:
        return "vochtig"
    if humidity < DRY:
        return "droog"
    return ""


def _tile(room: RoomView, x: float, y: float, w: float, h: float) -> str:
    parts = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h}" rx="6" '
        f'fill="{temp_fill(room.temp, room.comfort)}" stroke="{LINE}" stroke-width="1"/>',
        _t(x + 10, y + 20, room.name, 12.5, INK, "bold", "start"),
    ]
    if room.main:
        parts.append(
            f'<circle cx="{x + w - 12:.1f}" cy="{y + 15:.1f}" r="4" fill="{SUPPLY}"><title>hoofdkamer</title></circle>'
        )
    if room.temp_text:
        parts.append(
            _t(x + 10, y + 52, room.temp_text, 22, INK if room.temp is not None else MUTED, "bold", "start", MONO)
        )
    elif not room.humidity_text:
        parts.append(_t(x + 10, y + 50, "geen sensor", 12, MUTED, anchor="start"))
    if room.humidity_text:
        note = humidity_note(room.humidity)
        hum_y = y + h - 14
        drop_x = x + 16
        parts.append(
            f'<path d="M{drop_x:.1f} {hum_y - 11:.1f} q5 6.5 5 10 a5 5 0 0 1 -10 0 q0 -3.5 5 -10z" '
            f'fill="{RETURN}" fill-opacity="0.75"/>'
        )
        parts.append(_t(x + 27, hum_y, f"{room.humidity_text} RV", 12, INK, anchor="start", family=MONO))
        if note:
            parts.append(_t(x + w - 8, hum_y, note, 11, "#e8590c", "bold", "end"))
    return "".join(parts)


def _floor_height(floor: FloorView) -> float:
    rows = max(1, math.ceil(len(floor.rooms) / COLS))
    return FLOOR_PAD + rows * TILE_H + (rows - 1) * GAP + 14


def house_svg(floors: list[FloorView], data: Source) -> str:
    """Floors top down as given; an empty list draws an empty house."""
    floors = sorted(floors, key=lambda f: -f.level) or [FloorView("", 0, ())]
    above = [f for f in floors if f.level >= 0] or floors[:1]
    below = [f for f in floors if f not in above]
    inner_x, inner_w = HOUSE_X + 12, HOUSE_W - 24
    riser_x = HOUSE_X + HOUSE_W - 14

    walls_top = TOP + ROOF_H
    y = walls_top
    p_tiles: list[str] = []
    slabs: list[float] = []
    ground_y = walls_top
    for floor in [*above, *below]:
        h = _floor_height(floor)
        n = len(floor.rooms)
        cols = min(COLS, max(2, n))  # a lone room takes half the floor, not all of it
        tile_w = (inner_w - 18 - GAP * (cols - 1)) / cols  # leaves room for the riser on the right
        if floor.name:
            p_tiles.append(_t(inner_x, y + 17, floor.name, 11, MUTED, anchor="start"))
        for i, room in enumerate(floor.rooms):
            col, row = i % cols, i // cols
            p_tiles.append(
                _tile(room, inner_x + col * (tile_w + GAP), y + FLOOR_PAD + row * (TILE_H + GAP), tile_w, TILE_H)
            )
        if not floor.rooms:
            p_tiles.append(_t(inner_x + inner_w / 2, y + FLOOR_PAD + 40, "Nog geen kamers", 13, MUTED))
        y += h
        slabs.append(y)
        if floor is above[-1]:
            ground_y = y
    walls_bottom = y
    height = walls_bottom + 30

    hz = data.value("compressor_hz") or 0.0
    heating = hz > 0 and data.value("priority") != PRIO_HW
    fan_cx, fan_cy = 30 + UNIT_W / 2, ground_y - 12 - UNIT_H / 2
    p: list[str] = [
        "<style>.flow{stroke-dasharray:9 9;animation:hzflow 1s linear infinite}"
        ".rev{animation-direction:reverse}@keyframes hzflow{to{stroke-dashoffset:-18}}"
        f".fan{{transform-origin:{fan_cx}px {fan_cy}px;animation:hzspin 1.4s linear infinite}}"
        "@keyframes hzspin{to{transform:rotate(360deg)}}</style>",
        f'<path d="M{HOUSE_X - 22} {walls_top} L{HOUSE_X + HOUSE_W / 2} {TOP} L{HOUSE_X + HOUSE_W + 22} {walls_top} Z" '
        f'fill="#f8f9fa" stroke="{MUTED}" stroke-width="2" stroke-linejoin="round"/>',
    ]
    if below:  # earth around the basement
        p.append(
            f'<rect x="10" y="{ground_y}" width="{WIDTH - 20}" height="{walls_bottom - ground_y + 16}" fill="#f4efe8"/>'
        )
    p.append(
        f'<rect x="{HOUSE_X}" y="{walls_top}" width="{HOUSE_W}" height="{walls_bottom - walls_top}" '
        f'fill="#fff" stroke="{MUTED}" stroke-width="2"/>'
    )
    for slab in slabs[:-1]:
        p.append(
            f'<line x1="{HOUSE_X}" y1="{slab}" x2="{HOUSE_X + HOUSE_W}" y2="{slab}" '
            f'stroke="{MUTED}" stroke-width="1.5"/>'
        )
    p.append(f'<line x1="10" y1="{ground_y}" x2="{WIDTH - 10}" y2="{ground_y}" stroke="{LINE}" stroke-width="2"/>')

    # Pipes before the tiles, so the riser passes behind nothing it should cover.
    unit_x, unit_y = 30, ground_y - 12 - UNIT_H
    sx = unit_x + UNIT_W
    supply_y, return_y = ground_y - 16, ground_y - 6
    top_y = walls_top + 14
    p.append(_pipe(f"M{sx} {supply_y} H{riser_x - 5} V{top_y}", SUPPLY, heating, 3.5))
    p.append(_pipe(f"M{riser_x + 3} {top_y} V{return_y} H{sx}", RETURN, heating, 3.5))
    p.append(f'<path d="M{riser_x - 5} {top_y} H{riser_x + 3}" stroke="{LINE}" stroke-width="3" fill="none"/>')
    label_x = (sx + HOUSE_X) / 2
    p.append(_t(label_x, supply_y - 8, f"aanvoer {data.text('supply_temp')}", 11.5, SUPPLY, anchor="middle"))
    p.append(_t(label_x, return_y + 17, f"retour {data.text('return_temp')}", 11.5, RETURN, anchor="middle"))
    p.extend(p_tiles)

    # Outdoor unit beside the house, with the outdoor temperature above it.
    p.append(_t(unit_x, unit_y - 40, "Buiten", 11, MUTED, anchor="start"))
    p.append(
        _t(
            unit_x,
            unit_y - 20,
            data.text("outdoor_temp"),
            18,
            INK if data.has("outdoor_temp") else MUTED,
            "bold",
            "start",
            MONO,
        )
    )
    p.append(
        f'<rect x="{unit_x}" y="{unit_y}" width="{UNIT_W}" height="{UNIT_H}" rx="8" fill="#f1f3f5" '
        f'stroke="{MUTED}" stroke-width="1.5"/>'
    )
    blades = "".join(
        f'<ellipse cx="{fan_cx}" cy="{fan_cy - 13}" rx="6" ry="13" fill="{MUTED}" fill-opacity="0.6" '
        f'transform="rotate({a} {fan_cx} {fan_cy})"/>'
        for a in (0, 120, 240)
    )
    p.append(f'<circle cx="{fan_cx}" cy="{fan_cy}" r="30" fill="#fff" stroke="{MUTED}" stroke-width="1.5"/>')
    p.append(f'<g class="fan">{blades}</g>' if hz > 0 else f"<g>{blades}</g>")
    status = "compressor uit" if hz <= 0 else f"{hz:.0f} Hz" + (" · warm water" if not heating else "")
    p.append(_t(unit_x + UNIT_W / 2, ground_y + 18, status, 12, INK if hz > 0 else MUTED, anchor="middle"))

    body = "".join(p)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" font-family="{SANS}" '
        f'role="img" aria-label="Huis met verdiepingen, kamers en warmtepomp">{body}</svg>'
    )

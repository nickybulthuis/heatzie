"""House schematic: the rooms with temperature and humidity, and the heat pump that heats them.

An SVG drawing for the Kamers page: a house with one tile per room, coloured
by temperature, and the outdoor unit beside it with supply and return pipes
running into the house. Flow is animated while the compressor heats. Values
come in through a ``RoomView`` per room and the same ``Source`` protocol as the
installation schematic, so missing values show "–".
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from heatzie.ui.schematic import INK, LINE, MONO, MUTED, PRIO_HW, RETURN, SANS, SUPPLY, Source, _pipe, _t

WIDTH = 900
COLS = 3
TILE_H = 104
GAP = 10
HOUSE_X, HOUSE_W = 250, 620
ROOF_H = 92
TOP = 34

HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark


@dataclass(frozen=True)
class RoomView:
    name: str
    temp: float | None
    temp_text: str
    humidity: float | None
    humidity_text: str  # "" when the room has no humidity sensor, "–" when it has no recent value
    main: bool = False


def temp_fill(temp: float | None) -> str:
    """Tile colour: blue when cool, green when comfortable, orange to red when warm."""
    if temp is None:
        return "#f1f3f5"
    for limit, color in ((16.0, "#a5d8ff"), (18.0, "#d0ebff"), (19.0, "#e6fcf5"), (22.0, "#d3f9d8"), (24.0, "#ffe8cc")):
        if temp < limit:
            return color
    return "#ffc9c9"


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
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{temp_fill(room.temp)}" '
        f'stroke="{LINE}" stroke-width="1"/>',
        _t(x + 12, y + 22, room.name, 13.5, INK, "bold", "start"),
    ]
    if room.main:
        parts.append(_t(x + w - 10, y + 21, "hoofdkamer", 10.5, MUTED, anchor="end"))
    parts.append(_t(x + 12, y + 60, room.temp_text, 26, INK if room.temp is not None else MUTED, "bold", "start", MONO))
    if room.humidity_text:  # empty when the room has no humidity sensor
        note = humidity_note(room.humidity)
        hum_y = y + h - 16
        drop_x = x + 18
        parts.append(
            f'<path d="M{drop_x} {hum_y - 11} q5.5 7 5.5 10.5 a5.5 5.5 0 0 1 -11 0 q0 -3.5 5.5 -10.5z" '
            f'fill="{RETURN}" fill-opacity="0.75"/>'
        )
        parts.append(_t(x + 30, hum_y, f"{room.humidity_text} RV", 13, INK, anchor="start", family=MONO))
        if note:
            parts.append(_t(x + w - 10, hum_y, note, 12, "#e8590c", "bold", "end"))
    return "".join(parts)


def house_svg(rooms: list[RoomView], data: Source) -> str:
    n = max(1, len(rooms))
    cols = min(COLS, n)
    rows = math.ceil(n / cols)
    walls_top = TOP + ROOF_H
    inner_x, inner_w = HOUSE_X + 14, HOUSE_W - 28
    tile_w = (inner_w - GAP * (cols - 1)) / cols
    floor_y = walls_top + 14 + rows * (TILE_H + GAP)  # the heating pipes run along the floor
    walls_bottom = floor_y + 26
    height = walls_bottom + 26

    hz = data.value("compressor_hz") or 0.0
    heating = hz > 0 and data.value("priority") != PRIO_HW
    p: list[str] = [
        "<style>.flow{stroke-dasharray:9 9;animation:hzflow 1s linear infinite}"
        ".rev{animation-direction:reverse}@keyframes hzflow{to{stroke-dashoffset:-18}}"
        ".fan{transform-origin:95px " + str(walls_bottom - 62) + "px;animation:hzspin 1.4s linear infinite}"
        "@keyframes hzspin{to{transform:rotate(360deg)}}</style>",
        # House: roof, walls, ground.
        f'<path d="M{HOUSE_X - 22} {walls_top} L{HOUSE_X + HOUSE_W / 2} {TOP} L{HOUSE_X + HOUSE_W + 22} {walls_top} Z" '
        f'fill="#f8f9fa" stroke="{MUTED}" stroke-width="2" stroke-linejoin="round"/>',
        f'<rect x="{HOUSE_X}" y="{walls_top}" width="{HOUSE_W}" height="{walls_bottom - walls_top}" '
        f'fill="#fff" stroke="{MUTED}" stroke-width="2"/>',
        f'<line x1="10" y1="{walls_bottom}" x2="{WIDTH - 10}" y2="{walls_bottom}" stroke="{LINE}" stroke-width="2"/>',
    ]
    for i, room in enumerate(rooms):
        col, row = i % cols, i // cols
        x = inner_x + col * (tile_w + GAP)
        y = walls_top + 14 + row * (TILE_H + GAP)
        p.append(_tile(room, x, y, tile_w, TILE_H))
    if not rooms:
        p.append(_t(HOUSE_X + HOUSE_W / 2, walls_top + 70, "Nog geen kamersensoren", 14, MUTED))

    # Outdoor unit beside the house, with the outdoor temperature above it.
    unit_x, unit_y, unit_w, unit_h = 30, walls_bottom - 112, 130, 100
    p.append(_t(unit_x, unit_y - 46, "Buiten", 11, MUTED, anchor="start"))
    p.append(
        _t(
            unit_x,
            unit_y - 26,
            data.text("outdoor_temp"),
            18,
            INK if data.has("outdoor_temp") else MUTED,
            "bold",
            "start",
            MONO,
        )
    )
    p.append(
        f'<rect x="{unit_x}" y="{unit_y}" width="{unit_w}" height="{unit_h}" rx="8" fill="#f1f3f5" '
        f'stroke="{MUTED}" stroke-width="1.5"/>'
    )
    fan_cx, fan_cy = 95, walls_bottom - 62
    blades = "".join(
        f'<ellipse cx="{fan_cx}" cy="{fan_cy - 13}" rx="6" ry="13" fill="{MUTED}" fill-opacity="0.6" '
        f'transform="rotate({a} {fan_cx} {fan_cy})"/>'
        for a in (0, 120, 240)
    )
    p.append(f'<circle cx="{fan_cx}" cy="{fan_cy}" r="30" fill="#fff" stroke="{MUTED}" stroke-width="1.5"/>')
    p.append(f'<g class="fan">{blades}</g>' if hz > 0 else f"<g>{blades}</g>")
    status = "compressor uit" if hz <= 0 else f"{hz:.0f} Hz" + (" · warm water" if not heating else "")
    p.append(_t(unit_x + unit_w / 2, walls_bottom + 18, status, 12, INK if hz > 0 else MUTED, anchor="middle"))

    # Supply and return from the unit along the floor of the house.
    sx = unit_x + unit_w
    supply_y, return_y = floor_y - 4, floor_y + 8
    end_x = HOUSE_X + HOUSE_W - 24
    p.append(_pipe(f"M{sx} {supply_y} H{end_x}", SUPPLY, heating, 4))
    p.append(_pipe(f"M{end_x} {return_y} H{sx}", RETURN, heating, 4))
    p.append(f'<path d="M{end_x} {supply_y} v{return_y - supply_y}" stroke="{LINE}" stroke-width="3" fill="none"/>')
    label_x = (sx + HOUSE_X) / 2
    p.append(_t(label_x, supply_y - 9, f"aanvoer {data.text('supply_temp')}", 11.5, SUPPLY, anchor="middle"))
    p.append(_t(label_x, return_y + 19, f"retour {data.text('return_temp')}", 11.5, RETURN, anchor="middle"))

    body = "".join(p)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" font-family="{SANS}" '
        f'role="img" aria-label="Huis met kamers en warmtepomp">{body}</svg>'
    )

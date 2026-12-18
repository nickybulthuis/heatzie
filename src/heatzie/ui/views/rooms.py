"""Huis: temperature and humidity per room, where in the house it is warmer or colder, and over time.

Room sensors come from MQTT (role ``room_temp`` and ``room_humidity``,
grouped by ``room``; chosen on Instellingen, where each room also gets a floor
and a side, see ``heatzie.layout``). At the top what the heat pump delivers
(outdoor, supply and return); then the house drawn like the schematic on Nu:
floors under the roof, front and back side by side, every room tinted by its
temperature, the heating flowing in from the pump, and the means per floor,
per side and of the whole house; how
floors and sides compare; and below, the history per floor and per room.
"""

from __future__ import annotations

import base64
import html
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.layout import (
    KINDS,
    LIVING,
    Layout,
    effective_layout,
    floor_means,
)
from heatzie.profiles import Register
from heatzie.ui import common as c
from heatzie.ui.glossary import intro
from heatzie.ui.schematic import (
    IDLE,
    INK,
    LINE,
    MONO,
    MUTED,
    PRIO_HEAT,
    PRIO_HW,
    RETURN,
    SANS,
    SUPPLY,
    _dot,
    _pipe,
    _t,
)
from heatzie.ui.views.now import status_line

# One colour per room, the same in every chart; one per floor, top to bottom from warm to cool.
ROOM_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#ae3ec9", "#e67700", "#0c8599", "#c2255c", "#5c940d", "#495057"]
FLOOR_COLORS = ["#ae3ec9", "#c2255c", "#e8590c", "#f08c00", "#2f9e44", "#1971c2", "#495057"]  # top floor first
HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark
UNPLACED = "Niet ingedeeld"
TEMP_SPAN = 8.0  # K: the room and floor charts show at least this much, so a 0.1 K sensor step is not a jump

# (background, border, text, label) from cold blue to hot red; grey without a value.
COLOURS = (
    ("#e7f5ff", "#a5d8ff", "#1864ab", "koud"),
    ("#e3fafc", "#99e9f2", "#0b7285", "koel"),
    ("#ebfbee", "#b2f2bb", "#2b8a3e", "goed"),
    ("#fff4e6", "#ffd8a8", "#d9480f", "warm"),
    ("#fff5f5", "#ffc9c9", "#c92a2a", "heet"),
)
NO_VALUE = ("#f8f9fa", "#dee2e6", "#868e96")
# Per kind of room the four limits between the colours, in °C: a bedroom is fine cooler than the living room,
# a bathroom warmer. The means (floor, side, whole house) and outdoors use the living-space limits.
LIMITS = {
    "woon": (17.0, 19.0, 22.5, 24.0),
    "slaap": (14.0, 16.0, 19.0, 21.0),
    "bad": (18.0, 20.0, 24.0, 26.0),
}


def band(temp: float | None, kind: str | None = None) -> tuple[str, str, str]:
    """(background, border, text) of a room by its temperature and kind (None: living space)."""
    if temp is None:
        return NO_VALUE
    limits = LIMITS.get(kind or LIVING, LIMITS[LIVING])
    return COLOURS[sum(temp >= limit for limit in limits)][:3]


def temp_color(temp: float | None) -> str:
    return band(temp)[2]


def humidity_note(humidity: float | None) -> str:
    if humidity is None:
        return ""
    if humidity > HUMID:
        return "vochtig"
    if humidity < DRY:
        return "droog"
    return ""


@dataclass(frozen=True)
class RoomNow:
    name: str
    temp: float | None = None
    humidity: float | None = None
    has_temp: bool = False
    has_humidity: bool = False
    trend: float | None = None  # °C change over the last hour
    sensor: bool = True

    @property
    def stale(self) -> bool:
        return self.sensor and self.temp is None and self.humidity is None

    @property
    def note(self) -> str:
        return humidity_note(self.humidity)


def _fresh(data: c.Data, reg: Register | None, max_age_s: float, now: float) -> float | None:
    if reg is None:
        return None
    ts, value = data.reg_value(reg)
    return value if ts is not None and value is not None and now - ts <= max_age_s else None


def rooms_now(data: c.Data, max_age_s: float, now: float | None = None, layout: Layout | None = None) -> list[RoomNow]:
    """The latest values per room in profile order, then the layout's rooms without a sensor; values older than
    ``max_age_s`` count as missing. The trend is the change since about an hour ago."""
    now = time.time() if now is None else now
    rooms = data.rooms()
    temps = {name: regs["temp"] for name, regs in rooms.items() if "temp" in regs}
    hour = data.reg_series(temps, int(now - 3900), step=60) if temps else pd.DataFrame()
    out = []
    for name, regs in rooms.items():
        t_reg, h_reg = regs.get("temp"), regs.get("humidity")
        temp = _fresh(data, t_reg, max_age_s, now)
        trend = None
        if temp is not None and name in hour and not hour[name].dropna().empty:
            first = hour[name].dropna()
            if (first.index[-1] - first.index[0]).total_seconds() >= 1800:
                trend = temp - float(first.iloc[0])
        out.append(
            RoomNow(name, temp, _fresh(data, h_reg, max_age_s, now), t_reg is not None, h_reg is not None, trend)
        )
    for name in layout.extra if layout else ():
        if name not in rooms:
            out.append(RoomNow(name, sensor=False))
    return out


def _num(value: float, decimals: int = 1) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def card(room: RoomNow, fill: bool = False, kind: str | None = None) -> str:
    """A room's card, tinted by its temperature: name, temperature with its trend, humidity on a small bar with
    the healthy 40-60 % band. With ``fill`` it is a room in the house picture: no frame of its own, it grows to
    share its part of the floor with the rooms beside it. ``kind`` sets the temperatures it is tinted by."""
    bg, border, ink = band(room.temp, kind)
    muted = "#868e96"
    parts = [
        f'<div style="font-weight:600;font-size:.92rem;color:#343a40;white-space:nowrap;overflow:hidden;'
        f'text-overflow:ellipsis">{html.escape(room.name)}</div>'
    ]
    if not room.sensor:
        parts.append(f'<div style="color:{muted};font-size:.82rem;margin-top:.35rem">geen sensor</div>')
    if room.has_temp:
        value = (
            f"{_num(room.temp)}<span style='font-size:.55em;font-weight:600'> °C</span>"
            if room.temp is not None
            else "–"
        )
        trend = ""
        if room.trend is not None and abs(room.trend) >= 0.1:
            arrow = "▲" if room.trend > 0 else "▼"
            trend = (
                f'<span style="font-size:.72rem;color:{muted};margin-left:.35rem;white-space:nowrap" '
                'title="sinds een uur geleden">'
                f"{arrow} {_num(abs(room.trend))}</span>"
            )
        parts.append(
            f'<div style="display:flex;align-items:baseline;flex-wrap:nowrap;white-space:nowrap;margin-top:.1rem">'
            f'<span style="font-family:{MONO};font-size:1.7rem;font-weight:700;'
            f"color:{ink if room.temp is not None else muted};"
            f'white-space:nowrap;line-height:1.2">{value}</span>{trend}</div>'
        )
    if room.has_humidity:
        h = room.humidity
        text = f"{h:.0f} %" if h is not None else "–"
        bar = ""
        if h is not None:
            dot = "#e8590c" if room.note else "#1c7ed6"
            bar = (
                '<div style="position:relative;flex:1;height:6px;border-radius:3px;background:rgba(0,0,0,.08);'
                'margin-left:.5rem;min-width:40px">'
                '<div style="position:absolute;left:40%;width:20%;top:0;bottom:0;background:rgba(47,158,68,.35);'
                'border-radius:3px"></div>'
                f'<div style="position:absolute;left:calc({max(0, min(100, h)):.0f}% - 4px);top:-2px;width:8px;'
                f'height:10px;border-radius:3px;background:{dot}"></div></div>'
            )
        note = (
            f'<span style="margin-left:.4rem;font-size:.7rem;font-weight:700;color:#e8590c">{room.note}</span>'
            if room.note
            else ""
        )
        parts.append(
            f'<div style="display:flex;align-items:center;margin-top:.3rem;font-size:.8rem;color:#495057">'
            f'<span style="font-family:{MONO};white-space:nowrap">💧 {text}</span>{bar}{note}</div>'
        )
    opacity = 0.55 if room.stale else 1
    box = (
        f"flex:1 1 {CARD_W}px;min-width:{CARD_W}px;min-height:{CARD_H}px;border:none;border-radius:0"
        if fill
        else f"flex:0 0 auto;width:{CARD_W}px;height:{CARD_H}px;border:1px solid {border};border-radius:12px"
    )
    return (
        f'<div style="{box};overflow:hidden;box-sizing:border-box;background:{bg};'
        f'padding:.55rem .8rem .6rem;opacity:{opacity}">{"".join(parts)}</div>'
    )


CARD_W, CARD_H, GAP = 178, 96, 8  # px: the cards of rooms outside the drawing


def floor_color(floor: str, layout: Layout) -> str:
    order = layout.floor_order()
    return FLOOR_COLORS[order.index(floor) % len(FLOOR_COLORS)] if floor in order else "#ced4da"


@dataclass(frozen=True)
class PumpNow:
    """What the heat pump gives the house right now, for the drawing."""

    outdoor: float | None = None
    supply: float | None = None
    ret: float | None = None
    heating: bool = False  # water flows to the heating (not to the boiler)


def pump_now(data: c.Data, max_age_s: float, now: float | None = None) -> PumpNow:
    now = time.time() if now is None else now

    def fresh(role: str) -> float | None:
        reg = data.reg(role)
        return _fresh(data, reg, max_age_s, now) if reg is not None else None

    hz, pump, prio, aux = fresh("compressor_hz"), fresh("pump_speed"), fresh("priority"), fresh("aux_heater")
    flowing = bool(hz) or bool(aux) or bool(pump)
    heating = prio == PRIO_HEAT or (flowing and prio is None) if prio != PRIO_HW else False
    return PumpNow(fresh("outdoor_temp"), fresh("supply_temp"), fresh("return_temp"), bool(heating and flowing))


# The drawing, in the style of the schematic on Nu. All in px of the SVG.
ROOM_W, ROOM_H = 188, 136  # a room
LEFT = 190  # outside on the left: the outdoor temperature and the pipes coming in
RISER = 44  # inside the left wall: the supply and return risers
RIGHT = 190  # outside on the right: the floor names and their means
ROOF_H, GROUND_H, BOTTOM = 120, 14, 58
MAX_PER_LANE = 3  # rooms side by side per side of a floor before the side gets a second row
WALL = "#495057"


def _num_c(value: float | None) -> str:
    return "–" if value is None else f"{_num(value)} °C"


def _room_svg(room: RoomNow, x: float, y: float, w: float, heating: bool, kind: str | None = None) -> str:
    """A room: tinted by its temperature, name, temperature with trend, humidity, and its heat emitter along
    the floor, flowing while the pump heats the house. ``kind`` sets the temperatures it is tinted by."""
    bg, _, ink = band(room.temp, kind)
    out = [f'<g opacity="{0.55 if room.stale else 1}">']
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{ROOM_H}" fill="{bg}"/>')
    out.append(_t(x + 14, y + 24, room.name, 13, INK, "bold", "start"))
    if not room.sensor:
        out.append(_t(x + 14, y + 48, "geen sensor", 11.5, MUTED, anchor="start"))
    elif room.has_temp:
        color = ink if room.temp is not None else MUTED
        unit = '<tspan font-size="13" dx="4">°C</tspan>' if room.temp is not None else ""
        trend = ""
        if room.trend is not None and abs(room.trend) >= 0.1:  # right after the unit, over the last hour
            arrow = "▲" if room.trend > 0 else "▼"
            trend = (
                f'<tspan font-size="11" font-weight="normal" fill="{MUTED}" font-family="{SANS}" dx="8">'
                f"{arrow} {_num(abs(room.trend))}</tspan>"
            )
        value = _num(room.temp) if room.temp is not None else "–"
        out.append(
            f'<text x="{x + 14}" y="{y + 58}" font-size="27" font-weight="bold" fill="{color}" '
            f'font-family="{MONO}">{value}{unit}{trend}</text>'
        )
    if room.has_humidity and room.humidity is not None:
        color = "#e8590c" if room.note else MUTED
        note = f" · {room.note}" if room.note else ""
        out.append(_t(x + 14, y + 80, f"💧 {room.humidity:.0f} %{note}", 11.5, color, anchor="start", family=MONO))
    out.append("</g>")
    return "".join(out)


def emitter_svg(kind: str | None, x: float, y: float, w: float, heating: bool) -> str:
    """The heat emitter of a room whose floor is at ``y``, drawn over the branch pipes: an underfloor loop
    between the branches, a radiator panel, a convector without fans, or one with fans that turn while the
    pump heats.
    Nothing when the type is not set."""
    hot = SUPPLY if heating else LINE
    fill = "#fff5f5" if heating else "#fff"
    if kind == "vloer":
        # Supply and return both zigzag between the branches, half a step apart, like the snail-shell
        # (bifilar) loop of underfloor heating: warm and cooled water side by side.
        n = int((w - 40) // 13)
        supply = " ".join(f"L{x + 16 + i * 13} {y - 26 if i % 2 else y - 12}" for i in range(1, n))
        back = " ".join(f"L{x + 22.5 + i * 13} {y - 16 if i % 2 else y - 30}" for i in range(1, n))
        return _pipe(f"M{x + 16} {y - 12} {supply}", SUPPLY, heating, 2) + _pipe(
            f"M{x + 22.5} {y - 30} {back}", RETURN, heating, 2, reverse=True
        )
    if kind == "radiator":
        rx, top, rw, rh = x + 22, y - 46, 56, 38
        fins = "".join(
            f'<line x1="{rx + i}" y1="{top + 5}" x2="{rx + i}" y2="{top + rh - 5}" stroke="{hot}" stroke-width="1.5"/>'
            for i in range(8, rw - 4, 8)
        )
        return (
            f'<rect x="{rx}" y="{top}" width="{rw}" height="{rh}" rx="4" fill="{fill}" stroke="{hot}" '
            f'stroke-width="2"/>{fins}'
            f'<line x1="{rx + 6}" y1="{top + rh}" x2="{rx + 6}" y2="{y - 6}" stroke="{hot}" stroke-width="2"/>'
            f'<line x1="{rx + rw - 6}" y1="{top + rh}" x2="{rx + rw - 6}" y2="{y - 6}" stroke="{hot}" '
            'stroke-width="2"/>'
        )
    if kind == "convector_zonder":
        # As tall as a radiator: a cabinet with the finned element in its bottom half only (thin lamellae,
        # closer together than a radiator's fins), nothing in the top half and no fans.
        cx, top, cw, ch = x + 22, y - 46, min(84, w - 44), 38
        lamellae = "".join(
            f'<line x1="{cx + i}" y1="{top + ch / 2}" x2="{cx + i}" y2="{top + ch - 5}" stroke="{hot}" '
            'stroke-width="1"/>'
            for i in range(6, int(cw) - 3, 4)
        )
        return (
            f'<rect x="{cx}" y="{top}" width="{cw}" height="{ch}" rx="4" fill="{fill}" stroke="{hot}" '
            f'stroke-width="2"/>{lamellae}'
            f'<line x1="{cx + 6}" y1="{top + ch}" x2="{cx + 6}" y2="{y - 6}" stroke="{hot}" stroke-width="2"/>'
            f'<line x1="{cx + cw - 6}" y1="{top + ch}" x2="{cx + cw - 6}" y2="{y - 6}" stroke="{hot}" '
            'stroke-width="2"/>'
        )
    if kind == "convector":
        # As tall as a radiator: a cabinet with the fans in the top and the lamellae in the bottom.
        cx, top, cw, ch = x + 22, y - 46, min(84, w - 44), 38
        lamellae = "".join(
            f'<line x1="{cx + i}" y1="{top + ch - 12}" x2="{cx + i}" y2="{top + ch - 5}" stroke="{hot}" '
            'stroke-width="1.5"/>'
            for i in range(7, int(cw) - 4, 6)
        )
        fans = []
        for i in range(2):
            fx, fy = cx + cw * (0.28 + 0.44 * i), top + (ch - 12) / 2 + 1  # centred above the lamellae
            blades = "".join(
                f'<path d="M{fx} {fy} C {fx - 3} {fy - 4}, {fx - 2} {fy - 8}, {fx} {fy - 8} '
                f'C {fx + 2} {fy - 8}, {fx + 3} {fy - 4}, {fx} {fy} Z" fill="{INK if heating else LINE}" '
                f'transform="rotate({a} {fx} {fy})"/>'
                for a in (0, 120, 240)
            )
            spin = ' class="fan"' if heating else ""
            # The invisible circle makes the group's box square around the hub, so it turns about the hub.
            fans.append(
                f'<circle cx="{fx}" cy="{fy}" r="9" fill="#fff" stroke="{hot}" stroke-width="1.5"/>'
                f'<g{spin}><circle cx="{fx}" cy="{fy}" r="8" fill="none"/>{blades}</g>'
            )
        return (
            f'<rect x="{cx}" y="{top}" width="{cw}" height="{ch}" rx="4" fill="{fill}" stroke="{hot}" '
            f'stroke-width="2"/>{lamellae}{"".join(fans)}'
            f'<line x1="{cx + 6}" y1="{top + ch}" x2="{cx + 6}" y2="{y - 6}" stroke="{hot}" stroke-width="2"/>'
            f'<line x1="{cx + cw - 6}" y1="{top + ch}" x2="{cx + cw - 6}" y2="{y - 6}" stroke="{hot}" '
            'stroke-width="2"/>'
        )
    return ""


def house_svg(rooms: list[RoomNow], layout: Layout, pump: PumpNow | None = None) -> tuple[str, int]:
    """The house in cross-section, drawn like the schematic: a roof with the mean of the whole house, the
    floors stacked under it (name and mean on the right), the groups side by side split by a wall (name and mean
    under the ground), every room tinted by its temperature with its heat emitter, and the heating: supply and
    return coming in from the heat pump on the left, up the risers and along every floor through the rooms,
    flowing while the pump heats the house. Returns the SVG and its width. Rooms without a floor are left out
    (they are shown apart)."""
    pump = pump or PumpNow()
    by_floor: dict[str, dict[str, list[RoomNow]]] = {}
    for r in rooms:
        place = layout.place(r.name)
        if place.floor:
            by_floor.setdefault(place.floor, {}).setdefault(place.group or "", []).append(r)
    lanes = [x for x in layout.group_order() if any(x in sides for sides in by_floor.values())]
    if any("" in sides for sides in by_floor.values()) or not lanes:
        lanes.append("")
    floors = [f for f in layout.floor_order() if f in by_floor]
    placed = [r for sides in by_floor.values() for side in sides.values() for r in side]
    means = floor_means({r.name: r.temp for r in placed}, layout)
    temps = [r.temp for r in placed if r.temp is not None]

    per_lane = [min(MAX_PER_LANE, max(len(sides.get(lane, [])) for sides in by_floor.values()) or 1) for lane in lanes]
    rows = {f: max(-(-len(by_floor[f].get(lane, [])) // MAX_PER_LANE) or 1 for lane in lanes) for f in floors}
    x0 = LEFT
    lane_x = []
    x = x0 + RISER
    for n in per_lane:
        lane_x.append(x)
        x += n * ROOM_W
    x1 = x  # the right wall
    width = x1 + RIGHT
    top = 24 + ROOF_H
    floor_y = {}
    y = top
    for f in floors:
        floor_y[f] = y
        y += rows[f] * ROOM_H
    ground = y
    height = ground + GROUND_H + BOTTOM
    heat = pump.heating

    p = [
        "<style>.flow{stroke-dasharray:9 9;animation:hzflow 1s linear infinite}"
        "@keyframes hzflow{to{stroke-dashoffset:-18}}"
        ".fan{transform-box:fill-box;transform-origin:center;animation:hzspin 1.2s linear infinite}"
        "@keyframes hzspin{to{transform:rotate(360deg)}}</style>"
    ]
    # Roof with chimney; the mean of the whole house in the gable.
    mid = (x0 + x1) / 2
    p.append(
        f'<rect x="{x1 - 120}" y="{top - ROOF_H + 18}" width="26" height="70" fill="#f1f3f5" stroke="{LINE}" '
        'stroke-width="2"/>'
    )
    p.append(
        f'<path d="M{x0 - 22} {top} L{mid} {top - ROOF_H + 6} L{x1 + 22} {top} Z" fill="#fff" '
        f'stroke="{WALL}" stroke-width="3" stroke-linejoin="round"/>'
    )
    p.append(_t(mid, top - 46, "HELE HUIS", 10.5, MUTED, spacing=2))
    whole = sum(temps) / len(temps) if temps else None
    p.append(_t(mid, top - 18, _num_c(whole), 20, temp_color(whole), "bold", family=MONO))

    # Rooms, floor by floor.
    walls: list[str] = []
    emitters: list[str] = []  # drawn last, over the pipes
    for f in floors:
        fy = floor_y[f]
        for j, lane in enumerate(lanes):
            side = by_floor[f].get(lane, [])
            lane_w = per_lane[j] * ROOM_W
            for k, room in enumerate(side):
                row, col = divmod(k, MAX_PER_LANE)
                in_row = min(MAX_PER_LANE, len(side) - row * MAX_PER_LANE)
                w = lane_w / in_row  # the rooms share their side of the floor
                kind = layout.place(room.name).kind
                p.append(_room_svg(room, lane_x[j] + col * w, fy + row * ROOM_H, w, heat, kind))
                emitters.append(
                    emitter_svg(layout.place(room.name).heating, lane_x[j] + col * w, fy + (row + 1) * ROOM_H, w, heat)
                )
                if col:
                    wx = lane_x[j] + col * w
                    walls.append(
                        f'<line x1="{wx}" y1="{fy + row * ROOM_H}" x2="{wx}" y2="{fy + (row + 1) * ROOM_H}" '
                        f'stroke="{LINE}" stroke-width="1.5"/>'
                    )
            if not side:
                p.append(
                    f'<rect x="{lane_x[j]}" y="{fy}" width="{per_lane[j] * ROOM_W}" height="{rows[f] * ROOM_H}" '
                    'fill="#f8f9fa"/>'
                )
        # Floor name and mean on the right, with the floor's colour.
        cy = fy + rows[f] * ROOM_H / 2
        p.append(f'<rect x="{x1 + 30}" y="{cy - 26}" width="4" height="52" rx="2" fill="{floor_color(f, layout)}"/>')
        p.append(_t(x1 + 44, cy - 8, f, 12.5, INK, "bold", "start"))
        if f in means:
            p.append(_t(x1 + 44, cy + 14, f"gem. {_num_c(means[f])}", 13, temp_color(means[f]), "bold", "start", MONO))

    # Thin walls between rooms (collected above), the wall between the sides, floors and the outer walls.
    p.extend(walls)
    for f in floors:
        for r in range(1, rows[f]):
            y_ = floor_y[f] + r * ROOM_H
            p.append(f'<line x1="{x0}" y1="{y_}" x2="{x1}" y2="{y_}" stroke="{LINE}" stroke-width="1.5"/>')
    for wx in lane_x[1:]:
        p.append(f'<line x1="{wx}" y1="{top}" x2="{wx}" y2="{ground}" stroke="{WALL}" stroke-width="3"/>')
    for f in floors[1:]:
        p.append(f'<line x1="{x0}" y1="{floor_y[f]}" x2="{x1}" y2="{floor_y[f]}" stroke="{WALL}" stroke-width="4"/>')
    p.append(
        f'<rect x="{x0}" y="{top}" width="{x1 - x0}" height="{ground - top}" fill="none" stroke="{WALL}" '
        'stroke-width="5"/>'
    )
    # Ground.
    p.append(
        f'<rect x="{x0 - 60}" y="{ground + 2}" width="{x1 - x0 + 120}" height="{GROUND_H}" rx="4" fill="#d8c3a5"/>'
    )
    p.append(f'<rect x="{x0 - 60}" y="{ground + 2}" width="{x1 - x0 + 120}" height="5" fill="#8ce99a"/>')

    # Heating: in from the pump under the ground, up the risers, along each floor.
    sx, rx_ = x0 + 14, x0 + 28
    ys = ground + GROUND_H - 4
    # The risers go only as high as the highest branch, not up to the ceiling.
    highest = floor_y[floors[0]] + ROOM_H
    p.append(_pipe(f"M14 {ys - 26} H{sx} V{highest - 12}", SUPPLY, heat, 3.5))
    p.append(_pipe(f"M{rx_} {highest - 30} V{ys - 16} H14", RETURN, heat, 3.5))
    for f in floors:
        for r in range(rows[f]):
            fb = floor_y[f] + (r + 1) * ROOM_H
            # Supply along the floor; at the far end it turns up into the return, which runs back to its riser.
            p.append(_pipe(f"M{sx} {fb - 12} H{x1 - 12}", SUPPLY, heat, 2))
            p.append(_pipe(f"M{x1 - 12} {fb - 12} V{fb - 30} H{rx_}", RETURN, heat, 2))
            p.append(_dot(sx, fb - 12, SUPPLY if heat else IDLE))
            p.append(_dot(rx_, fb - 30, RETURN if heat else IDLE))
    p.extend(emitters)
    p.append(_t(14, ys - 64, "VAN DE WARMTEPOMP", 10.5, MUTED, anchor="start", spacing=1.5))
    p.append(_t(14, ys - 46, f"aanvoer {_num_c(pump.supply)}", 12, SUPPLY if heat else MUTED, "bold", "start", MONO))
    p.append(_t(14, ys + 4, f"retour {_num_c(pump.ret)}", 12, RETURN if heat else MUTED, "bold", "start", MONO))
    p.append(_t(14, ys + 22, "verwarmt het huis" if heat else "verwarmt nu niet", 11, MUTED, anchor="start"))

    # Outside: the outdoor temperature next to the roof.
    if pump.outdoor is not None:
        p.append(_t(14, top - 64, "BUITEN", 10.5, MUTED, anchor="start", spacing=2))
        p.append(_t(14, top - 40, _num_c(pump.outdoor), 20, temp_color(pump.outdoor), "bold", "start", MONO))

    # The sides under the ground, with their mean.
    for j, lane in enumerate(lanes):
        cx = lane_x[j] + per_lane[j] * ROOM_W / 2
        name = lane or "Overig"
        p.append(_t(cx, ground + GROUND_H + 24, name.upper(), 10.5, WALL, "bold", spacing=1.5))
        lane_t = [r.temp for r in placed if r.temp is not None and (layout.place(r.name).group or "") == lane]
        if lane_t and len(lanes) > 1:
            m = sum(lane_t) / len(lane_t)
            p.append(_t(cx, ground + GROUND_H + 44, f"gem. {_num_c(m)}", 13, temp_color(m), "bold", family=MONO))

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
        f'height="{height}" font-family="{SANS}">{"".join(p)}</svg>'
    )
    return svg, width


def _range(lo: float | None, hi: float | None) -> str:
    if lo is None:
        return f"&lt; {_num(hi)}"
    if hi is None:
        return f"≥ {_num(lo)}"
    return f"{_num(lo)}–{_num(hi)}"


def legend(rooms: list[RoomNow], layout: Layout) -> str:
    """What the colours mean: a row per kind of room in use (living space at least, as the means use it), each
    colour with its temperatures in °C."""
    used = {layout.place(r.name).kind or LIVING for r in rooms if r.has_temp} | {LIVING}
    rows = []
    for kind in (k for k in KINDS if k in used):
        limits = LIMITS[kind]
        edges = [None, *limits, None]
        chips = "".join(
            f'<span style="display:inline-flex;align-items:center;margin-right:.9rem;white-space:nowrap">'
            f'<span style="display:inline-block;width:14px;height:14px;border-radius:3px;background:{bg};'
            f'border:1px solid {border};margin-right:.35rem"></span>'
            f'<span style="color:{ink};font-weight:600">{label}</span>'
            f'<span style="color:#868e96;margin-left:.3rem;font-family:{MONO}">{_range(edges[i], edges[i + 1])}</span>'
            "</span>"
            for i, (bg, border, ink, label) in enumerate(COLOURS)
        )
        rows.append(
            '<div style="display:flex;flex-wrap:wrap;align-items:center;margin-top:.3rem">'
            f'<span style="width:7rem;font-weight:600;color:#495057">{KINDS[kind]}</span>{chips}</div>'
        )
    return (
        '<div style="font-size:.8rem;margin-top:.6rem">'
        '<div style="color:#868e96">Kleur per kamer naar temperatuur (°C), per soort kamer; de gemiddelden '
        "kleuren als woonruimte. De soort kies je bij Instellingen.</div>"
        f"{''.join(rows)}</div>"
    )


def house_grid(rooms: list[RoomNow], layout: Layout, pump: PumpNow | None = None) -> str:
    """The drawing as an image (st.html strips inline SVG), and the rooms without a floor as cards below it,
    then the legend of the colours. Without any floor set, only the cards and the legend."""
    loose = [r for r in rooms if not layout.place(r.name).floor]
    cards = (
        f'<div style="display:flex;flex-wrap:wrap;gap:{GAP}px">'
        f"{''.join(card(r, kind=layout.place(r.name).kind) for r in loose)}</div>"
    )
    key = legend(rooms, layout) if any(r.has_temp for r in rooms) else ""
    if len(loose) == len(rooms):
        return cards + key
    svg, width = house_svg(rooms, layout, pump)
    out = (
        f'<img src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}" alt="Het huis" '
        f'style="width:{width}px;max-width:100%;height:auto">'
    )
    if loose:
        out += f'<div style="margin:1rem 0 .3rem;font-size:.82rem;color:#868e96">Niet ingedeeld</div>{cards}'
    return out + key


def pump_strip(data: c.Data, max_age_s: float, now: float | None = None) -> list[tuple[str, str, str]]:
    """(label, value, colour) for outdoor, supply (with its target) and return; only what the pump supplies, and
    nothing at all while none of it is recent (no heat pump connected yet, or the pump not answering)."""
    now = time.time() if now is None else now
    out = []
    fresh = False
    for role, label, color in (
        ("outdoor_temp", "Buiten", c.COLORS["outdoor"]),
        ("supply_temp", "Aanvoer", c.COLORS["supply"]),
        ("return_temp", "Retour", c.COLORS["return"]),
    ):
        reg = data.reg(role)
        if reg is None:
            continue
        value = _fresh(data, reg, max_age_s, now)
        fresh = fresh or value is not None
        text = c.fmt(value, reg)
        if role == "supply_temp" and data.reg("supply_target") is not None:
            target = _fresh(data, data.reg("supply_target"), max_age_s, now)
            if target is not None:
                text += f" (doel {c.fmt(target, data.reg('supply_target'))})"
        out.append((label, text, color))
    return out if fresh else []


def render() -> None:
    st.header("Huis")
    intro(
        "De warmtepomp regelt op de buitentemperatuur en weet niet hoe warm het binnen is. Met kamersensoren zie je "
        "hier per kamer en per verdieping hoe warm en vochtig het is, en of de stooklijn bij je huis past."
    )
    if not c.Data.load().rooms():
        from heatzie.ui.pages import link  # late: pages imports the views

        st.info(
            "Nog geen kamersensoren. Stel op de pagina Instellingen de MQTT-broker in en kies welke "
            "sensoren je wilt bijhouden."
        )
        link("instellingen", "Naar Instellingen", ":material/arrow_forward:")
        return
    live()
    curve_check()
    st.subheader("Verloop")
    _, since, _, _ = c.period_picker("rooms_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    history(since)


@st.fragment(run_every=c.refresh_s())
def live() -> None:
    data = c.Data.load()
    s = c.settings()
    max_age = max(s.mqtt_max_age_s, 3 * s.poll_interval)
    layout = effective_layout(s.data_dir, s.simulate)
    strip = pump_strip(data, max_age)
    if strip:
        state = status_line(data)
        items = "".join(
            f'<div><div style="font-size:.75rem;color:#868e96">{label}</div>'
            f'<div style="font-family:{MONO};font-weight:700;font-size:1.05rem;color:{color}">'
            f"{html.escape(text)}</div></div>"
            for label, text, color in strip
        )
        st.html(
            f'<div style="display:inline-flex;flex-wrap:wrap;gap:1.6rem;align-items:flex-end;padding:.5rem .9rem;'
            f'border:1px solid #e9ecef;border-radius:10px;background:#fcfcfd">{items}'
            f"{f'<div style=color:#495057>{html.escape(state)}</div>' if state else ''}</div>"
        )
    rooms = rooms_now(data, max_age, layout=layout)
    st.html(house_grid(rooms, layout, pump_now(data, max_age)))
    if not layout.configured:
        st.caption(
            "Geef op de pagina Instellingen elke kamer een verdieping en een groep (bijvoorbeeld voor- of "
            "achterzijde); dan zie je hier welk deel van het huis kouder of warmer is."
        )
    stale = [r.name for r in rooms if r.stale]
    if stale:
        st.caption("Geen recente meting van: " + ", ".join(stale) + ". Is de batterij leeg of de sensor buiten bereik?")
    humid = [f"{r.name} ({r.humidity:.0f} %)" for r in rooms if r.note == "vochtig"]
    if humid:
        st.caption(
            f"Boven {HUMID:.0f} % luchtvochtigheid: {', '.join(humid)}. Na douchen of koken is dat normaal; blijft het "
            "zo, dan is ventileren nodig tegen schimmel."
        )


CURVE_DAYS = 90  # days of history behind the curve check: one heating season's worth of recent weather
TARGET = 20.0  # °C, the default wanted indoor temperature


def curve_check() -> None:
    """Does the heating curve suit the house? Per heating day the mean indoor temperature against the mean outdoor
    temperature: indoors following the weather means the curve is too flat or too steep, a level line away from
    the wanted temperature means the shift is off. The pump regulates on outdoor temperature only, so this is the
    feedback it does not have itself."""
    from heatzie.ui.pages import link  # late: pages imports the views

    st.subheader("Past de stooklijn bij het huis?")
    data = c.Data.load()
    if not data.has("outdoor_temp"):
        st.caption(
            "Verschijnt zodra de warmtepomp de buitentemperatuur levert. Dan zie je per stookdag hoe warm het binnen "
            "werd bij welk weer, en of de stooklijn te vlak, te steil, te hoog of te laag staat."
        )
        return
    temps = {name: regs["temp"] for name, regs in data.rooms().items() if "temp" in regs}
    since = int(time.time() - CURVE_DAYS * 86400) // 3600 * 3600  # rounded so the cache can hit
    days = load_days(data, since, tuple(r.id for r in temps.values()), tuple(temps))
    if days.empty:
        st.info(
            "Nog geen stookdag met een hele dag metingen van binnen en buiten. Na een paar dagen verschijnt hier hoe "
            "het binnen meebeweegt met het weer."
        )
        return
    target = st.number_input(
        "Gewenste binnentemperatuur (°C)",
        min_value=15.0,
        max_value=25.0,
        value=TARGET,
        step=0.5,
        key="rooms_target",
        width=220,
        help="De temperatuur die je binnen wilt hebben. Alleen voor deze vergelijking; HeatZIE verandert niets aan de "
        "pomp.",
    )
    slope = a.indoor_slope(days)
    kind, text = a.curve_verdict(slope, float(days["house"].mean()), target)
    {"ok": st.success, "unknown": st.info}.get(kind, st.warning)(text)
    c.show(curve_chart(days, slope, target))
    layout = effective_layout(c.settings().data_dir, c.settings().simulate)
    curve_table(days, list(temps), layout)
    st.caption(
        f"Gemiddelden per dag over de laatste {CURVE_DAYS} dagen, alleen stookdagen (buiten gemiddeld tot "
        f"{a.HEATING_SEASON_MAX:.0f} °C) met minstens 18 uur metingen. Zon, koken, bezoek, nachtverlaging en "
        "thermostaatkranen beïnvloeden dit ook: lees het als een richting, niet als een meting. Verander één ding "
        "tegelijk en kijk een week later opnieuw."
    )
    link("stooklijn", "Naar de stooklijn van de pomp", ":material/arrow_forward:")


@st.cache_data(ttl=900, show_spinner="Stookdagen berekenen…")
def load_days(_data: c.Data, since: int, ids: tuple[str, ...], names: tuple[str, ...]) -> pd.DataFrame:
    """Daily means of outdoors, the house and each room; ``ids`` and ``names`` key the cache, ``_data`` is not
    hashed."""
    data = _data
    temps = {name: data.rooms()[name]["temp"] for name in names}
    indoor = data.reg_series(temps, since, step=3600)
    outdoor = data.reg_series({"outdoor": data.reg("outdoor_temp")}, since, step=3600)
    if indoor.empty or "outdoor" not in outdoor:
        return pd.DataFrame()
    return a.daily_indoor_outdoor(indoor, outdoor["outdoor"])


def curve_chart(days: pd.DataFrame, slope: float | None, target: float) -> go.Figure:
    fig = go.Figure()
    fig.add_hrect(y0=target - 0.5, y1=target + 0.5, fillcolor=c.COLORS["outdoor"], opacity=0.08, line_width=0)
    c.hline(fig, target, f"doel {_num(target)} °C", c.COLORS["outdoor"])
    age = (days.index.max() - days.index).days
    fig.add_trace(
        go.Scatter(
            x=days["outdoor"],
            y=days["house"],
            mode="markers",
            name="stookdag",
            marker=dict(size=9, color=-age, colorscale="Blues", cmin=-CURVE_DAYS, cmax=0, line=dict(width=0.5)),
            text=[d.strftime("%a %d-%m") for d in days.index],
            hovertemplate="%{text}<br>buiten %{x:.1f} °C<br>binnen %{y:.1f} °C<extra></extra>",
        )
    )
    if slope is not None:
        x = np.array([days["outdoor"].min(), days["outdoor"].max()])
        y = days["house"].mean() + slope * (x - days["outdoor"].mean())
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", name="trend", line=dict(color="#343a40", width=2)))
    fig.update_xaxes(title_text="buiten, gemiddeld per dag (°C) — kouder naar rechts", autorange="reversed")
    # At least 1.5 K around the target, so a tenth of a degree does not look like a slope.
    low = min(float(days["house"].min()), target - 1.5)
    high = max(float(days["house"].max()), target + 1.5)
    fig.update_yaxes(title_text="binnen, gemiddeld huis (°C)", range=[low - 0.2, high + 0.2])
    return c.layout(fig, height=360, hovermode="closest", title="Binnen tegen buiten per stookdag (donker = recent)")


def curve_table(days: pd.DataFrame, rooms: list[str], layout: Layout) -> None:
    """Per room how it follows the weather: a room that cools much more than the rest when it freezes gets too
    little of the heat (balancing, radiator size), not a reason to raise the whole curve."""
    rows = []
    for name in rooms:
        if name not in days:
            continue
        slope = a.indoor_slope(days, name)
        row: dict[str, object] = {"Kamer": name}
        if layout.configured:
            row["Verdieping"] = layout.place(name).floor or UNPLACED
        row["Gem. (°C)"] = round(float(days[name].mean()), 1) if days[name].notna().any() else None
        change = round(-slope * 10, 1) + 0.0 if slope is not None else None  # + 0.0: no "-0,0"
        row["Bij 10 °C kouder buiten"] = f"{c.nl(change, 1, sign=True)} °C" if change is not None else "–"
        rows.append(row)
    if len(rows) < 2:
        return
    with st.expander("Per kamer: wie zakt weg als het koud wordt?"):
        c.table(
            pd.DataFrame(rows),
            help={
                "Gem. (°C)": "De gemiddelde temperatuur in deze kamer over de stookdagen in de grafiek.",
                "Bij 10 °C kouder buiten": "Hoeveel warmer of kouder deze kamer wordt als het buiten 10 graden "
                "kouder is, uit de trend over de stookdagen. Rond 0: de kamer houdt zijn temperatuur.",
            },
            hide_index=True,
            width="stretch",
        )
        st.caption(
            "Zakt één kamer veel verder weg dan de rest, dan krijgt die kamer te weinig van de warmte: kijk naar "
            "inregelen of de radiator, niet naar de stooklijn van het hele huis."
        )


def history(since: int) -> None:
    data = c.Data.load()
    rooms = data.rooms()
    temps = {name: regs["temp"] for name, regs in rooms.items() if "temp" in regs}
    hums = {name: regs["humidity"] for name, regs in rooms.items() if "humidity" in regs}
    colors = {name: ROOM_COLORS[i % len(ROOM_COLORS)] for i, name in enumerate(rooms)}
    step = chart_step(since)
    temp_df = a.thin(data.reg_series(temps, since, step))
    hum_df = a.thin(data.reg_series(hums, since, step))
    if temp_df.empty and hum_df.empty:
        st.info("Nog geen metingen in deze periode.")
        return
    layout = effective_layout(c.settings().data_dir, c.settings().simulate)
    marks = data.marks(since)
    if not temp_df.empty and layout.configured:
        floor_chart(data, floor_series(temp_df, layout), since, layout, marks)
    if not temp_df.empty:
        temperature_chart(data, temp_df, colors, since, marks)
    if not hum_df.empty:
        humidity_chart(hum_df, colors, marks)
    summary(temps, hums, data, temp_df, hum_df)


def chart_step(since: int, now: float | None = None, max_points: int = 2000) -> int:
    """Seconds per point for the room charts: about ``max_points`` points over the period, at least a minute.

    The database averages per step, so a period with very many samples stays fast to load."""
    now = time.time() if now is None else now
    return max(60, int((now - since) / max_points))


def floor_series(temp_df: pd.DataFrame, layout: Layout) -> pd.DataFrame:
    """Mean temperature per floor over time (top floor first), from the rooms' temperatures per 15 minutes."""
    if temp_df.empty:
        return pd.DataFrame()
    df = temp_df.resample("15min").mean()
    out = {}
    for floor in layout.floor_order():
        rooms = [r for r in df.columns if layout.place(r).floor == floor]
        if rooms:
            out[floor] = df[rooms].mean(axis=1)
    return pd.DataFrame(out).dropna(how="all")


def floor_chart(data: c.Data, df: pd.DataFrame, since: int, layout: Layout, marks: pd.DataFrame) -> None:
    if df.empty:
        return
    flows = data.series(["supply_temp", "return_temp"], since).dropna(axis=1, how="all")
    fig = make_subplots(specs=[[{"secondary_y": not flows.empty}]])
    for floor in df.columns:
        fig.add_trace(
            go.Scatter(x=df.index, y=df[floor], name=floor, line=dict(color=floor_color(floor, layout), width=2.5))
        )
    for role, name in (("supply_temp", "Aanvoer"), ("return_temp", "Retour")):
        if role in flows:
            series = a.thin(flows[[role]])[role]
            fig.add_trace(
                go.Scatter(
                    x=series.index,
                    y=series,
                    name=data.label(role, name),
                    line=dict(color=c.COLORS["supply" if role == "supply_temp" else "return"], width=1, dash="dot"),
                    opacity=0.6,
                ),
                secondary_y=True,
            )
    fig.update_yaxes(title_text="verdieping (°C)", secondary_y=False, range=c.span_range(df, TEMP_SPAN))
    if not flows.empty:
        fig.update_yaxes(title_text="aanvoer en retour (°C)", secondary_y=True, showgrid=False)
    c.mark(fig, marks)
    c.show(c.layout(fig, height=340, title="Temperatuur per verdieping"))
    st.caption(
        "Gemiddelde van de kamers per verdieping, per kwartier"
        + ("; gestippeld aanvoer en retour van de warmtepomp." if not flows.empty else ".")
    )


def temperature_chart(data: c.Data, df: pd.DataFrame, colors: dict[str, str], since: int, marks: pd.DataFrame) -> None:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    for name in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df[name], name=name, line=dict(color=colors[name], width=2)))
    outdoor = data.series(["outdoor_temp"], since)
    if "outdoor_temp" in outdoor:
        outdoor = a.thin(outdoor)
        fig.add_trace(
            go.Scatter(
                x=outdoor.index,
                y=outdoor["outdoor_temp"],
                name=data.label("outdoor_temp", "Buiten"),
                line=dict(color=c.COLORS["outdoor"], dash="dot", width=1),
            ),
            secondary_y=True,
        )
        fig.update_yaxes(title_text="buiten (°C)", secondary_y=True, showgrid=False)
    if data.has("compressor_hz"):
        hz = data.series(["compressor_hz"], since)
        if "compressor_hz" in hz:
            c.shade(
                fig,
                a.runs(hz["compressor_hz"] > 0, c.max_gap_s()).tail(300),
                c.COLORS["hz"],
                "compressor aan",
                opacity=0.07,
            )
    fig.update_yaxes(title_text="kamer (°C)", secondary_y=False, range=c.span_range(df, TEMP_SPAN))
    c.mark(fig, marks)
    c.show(c.layout(fig, height=380, title="Temperatuur per kamer"))


def humidity_chart(df: pd.DataFrame, colors: dict[str, str], marks: pd.DataFrame) -> None:
    fig = go.Figure()
    fig.add_hrect(y0=40, y1=60, fillcolor=c.COLORS["outdoor"], opacity=0.07, line_width=0, layer="below")
    for name in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df[name], name=name, line=dict(color=colors[name], width=2)))
    c.hline(fig, HUMID, f"{HUMID:.0f} %", "#e8590c")
    c.hline(fig, DRY, f"{DRY:.0f} %", c.COLORS["return"])
    fig.update_yaxes(title_text="relatieve luchtvochtigheid (%)")
    c.mark(fig, marks)
    c.show(c.layout(fig, height=320, title="Luchtvochtigheid per kamer"))
    st.caption(
        "Groen: 40–60 %, prettig en gezond. Boven 65 % groeit schimmel makkelijker, onder 35 % is de lucht droog."
    )


SUMMARY_HELP = {
    "Gem. (°C)": "De gemiddelde temperatuur in de gekozen periode.",
    "Min (°C)": "De laagste gemeten temperatuur in de gekozen periode.",
    "Max (°C)": "De hoogste gemeten temperatuur in de gekozen periode.",
    "Gem. RV (%)": "De gemiddelde relatieve luchtvochtigheid. 40–60 % is prettig en gezond.",
    "Max RV (%)": "De hoogste relatieve luchtvochtigheid. Vaak boven 65 % geeft kans op schimmel.",
    "Laatste meting": "Wanneer de sensor voor het laatst een waarde stuurde. Lang geleden: werkt de sensor nog?",
}


def summary(
    temps: dict[str, Register], hums: dict[str, Register], data: c.Data, temp_df: pd.DataFrame, hum_df: pd.DataFrame
) -> None:
    """Mean, minimum and maximum per room over the period, from the series the charts show."""
    rows = []
    for name in dict.fromkeys([*temps, *hums]):
        row: dict[str, object] = {"Kamer": name}
        if name in temp_df:
            t = temp_df[name].dropna()
            if not t.empty:
                row |= {"Gem. (°C)": round(t.mean(), 1), "Min (°C)": round(t.min(), 1), "Max (°C)": round(t.max(), 1)}
        if name in hum_df:
            h = hum_df[name].dropna()
            if not h.empty:
                row |= {"Gem. RV (%)": round(h.mean()), "Max RV (%)": round(h.max())}
        reg = temps.get(name) or hums.get(name)
        ts = data.reg_value(reg)[0] if reg is not None else None
        row["Laatste meting"] = (
            pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(c.tz()).strftime("%d-%m %H:%M") if ts else "–"
        )
        rows.append(row)
    c.table(pd.DataFrame(rows), help=SUMMARY_HELP, hide_index=True, width="stretch")

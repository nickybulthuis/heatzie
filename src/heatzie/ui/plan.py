"""The house view: a picture with live values on it, in a dark, glassy style.

The picture is the house drawn in 3D from its floors and rooms
(``heatzie.ui.iso_house``), or your own (Instellingen → Plaat van het huis).
On top of it: a label of frosted glass per sensor, glowing
pulses of light along the pipes while the heat pump heats or makes hot water,
and a status chip. Everything is positioned in percent of the picture, so it
stays in place at any width.

Rendered as HTML (st.html drops inline SVG): the picture and the flows are
each an <img> of an SVG, the labels are positioned <div>s. Text scales with
the picture's width (container query units, with a fixed size for browsers
without them).
"""

from __future__ import annotations

import base64
import html
import time
from dataclasses import dataclass, replace
from pathlib import Path

from heatzie.plan import Flow, Marker, Plan, image_size, image_uri
from heatzie.profiles import Register
from heatzie.profiles.export import sensor_code
from heatzie.profiles.house import House, Room
from heatzie.profiles.roles import ROLES
from heatzie.profiles.rooms import HUMIDITY
from heatzie.ui import common as c
from heatzie.ui import iso_house
from heatzie.ui.schematic import MONO, PRIO_HW, SANS

HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark
ACCENT = "#66d9e8"  # labels of anything that is not a room temperature
NO_SENSOR = "#a5b4c8"  # rooms without a temperature sensor: plain glass
FLOW_COLORS = {"supply": "#ff6b6b", "return": "#4dabf7", "hot_water": "#ffa94d"}
DEFAULT_LABELS = {
    "outdoor_temp": "Buiten",
    "compressor_hz": "Compressor",
    "supply_temp": "Aanvoer",
    "return_temp": "Retour",
    "dhw_top": "Boiler",
}


def temp_accent(temp: float | None) -> str:
    """Glow of a room temperature: blue when cool, green when comfortable, orange to red when warm."""
    if temp is None:
        return "#868e96"
    for limit, color in ((17.0, "#4dabf7"), (19.0, "#74c0fc"), (22.5, "#69db7c"), (24.0, "#ffa94d")):
        if temp < limit:
            return color
    return "#ff6b6b"


def humidity_note(humidity: float | None) -> str:
    if humidity is None:
        return ""
    if humidity > HUMID:
        return "vochtig"
    if humidity < DRY:
        return "droog"
    return ""


@dataclass(frozen=True)
class MarkerView:
    x: float
    y: float
    label: str
    values: tuple[str, ...]  # one line per value; "–" when there is no recent value
    accent: str = ACCENT
    stale: bool = False
    note: str = ""  # "vochtig" / "droog"
    max_width: float | None = None  # percent of the picture: a room label stays within its room


@dataclass(frozen=True)
class FlowView:
    kind: str
    points: tuple[tuple[float, float], ...]
    active: bool


def register_label(reg: Register) -> str:
    """'Buiten (BT1)': the role's Dutch name, else the register's name, with its sensor code when it has one."""
    name = ROLES.get(reg.role, reg.name) if reg.role else reg.name
    code = sensor_code(reg.name)
    return f"{name} ({code})" if code and code not in name else name


def targets(data: c.Data) -> dict[str, str]:
    """Everything that can be placed: target -> label for the settings page.

    MQTT devices first (one marker shows all their values), then every pump register that answered."""
    out: dict[str, str] = {}
    for reg in data.profile.mqtt_registers:
        if reg.device and f"mqtt:{reg.device}" not in out:
            name = reg.room or reg.device
            out[f"mqtt:{reg.device}"] = f"{name} · Zigbee2MQTT" if name == reg.device else f"{name} ({reg.device})"
    usable = {r.id for r in data.regs_usable()}
    for reg in data.profile.modbus_registers:
        if reg.id in usable:
            out[f"reg:{reg.id}"] = f"{register_label(reg)} · {reg.id}"
    return out


def _fresh(data: c.Data, reg: Register, max_age_s: float, now: float) -> float | None:
    ts, value = data.reg_value(reg)
    return value if ts is not None and value is not None and now - ts <= max_age_s else None


def marker_view(data: c.Data, marker: Marker, max_age_s: float, now: float | None = None) -> MarkerView | None:
    """What a marker shows now; None when its sensor is no longer in the profile."""
    now = time.time() if now is None else now
    if marker.kind == "reg":
        reg = next((r for r in data.profile.registers if r.id == marker.key), None)
        if reg is None:
            return None
        value = _fresh(data, reg, max_age_s, now)
        accent = temp_accent(value) if reg.role == "room_temp" and value is not None else ACCENT
        return MarkerView(
            marker.x, marker.y, marker.label or register_label(reg), (c.fmt(value, reg),), accent, value is None
        )
    regs = [r for r in data.profile.mqtt_registers if r.device == marker.key]
    if not regs:
        return None
    lines, accent, stale, note = [], ACCENT, True, ""
    for reg in sorted(regs, key=lambda r: r.key == HUMIDITY):  # temperature before humidity
        value = _fresh(data, reg, max_age_s, now)
        stale = stale and value is None
        if reg.key == HUMIDITY:
            lines.append("–" if value is None else f"{value:.0f} % RV")
            note = humidity_note(value)
        else:
            lines.append(c.fmt(value, reg))
            if reg.role == "room_temp" and value is not None:
                accent = temp_accent(value)
    label = marker.label or regs[0].room or marker.key
    return MarkerView(marker.x, marker.y, label, tuple(lines), accent, stale, note)


def pump_state(data: c.Data) -> tuple[str, str, bool, bool]:
    """(text, colour, heating, hot water) for the status chip and the flows."""
    hz = data.value("compressor_hz") or 0.0
    if hz <= 0:
        return "Compressor uit", "#868e96", False, False
    if data.value("priority") == PRIO_HW:
        return f"Warm water · {hz:.0f} Hz", FLOW_COLORS["hot_water"], False, True
    return f"Verwarmen · {hz:.0f} Hz", FLOW_COLORS["supply"], True, False


def flow_views(plan: Plan, heating: bool, hot_water: bool) -> list[FlowView]:
    active = {"supply": heating, "return": heating, "hot_water": hot_water}
    return [FlowView(f.kind, f.points, active.get(f.kind, False)) for f in plan.flows if len(f.points) >= 2]


def marker_views(data: c.Data, plan: Plan, max_age_s: float) -> list[MarkerView]:
    now = time.time()
    return [v for m in plan.markers if (v := marker_view(data, m, max_age_s, now)) is not None]


def _grid() -> str:
    """Lines every 10 %, numbered, to help find a position."""
    line = "rgba(255,255,255,.28)"
    label = "position:absolute;font-size:10px;color:#fff;text-shadow:0 0 3px #000"
    parts = []
    for i in range(10, 100, 10):
        parts.append(
            f'<div style="position:absolute;left:{i}%;top:0;bottom:0;border-left:1px dashed {line}">'
            f'<span style="{label};top:2px;left:3px">{i}</span></div>'
            f'<div style="position:absolute;top:{i}%;left:0;right:0;border-top:1px dashed {line}">'
            f'<span style="{label};left:3px;top:1px">{i}</span></div>'
        )
    return "".join(parts)


def flows_svg(flows: list[FlowView], size: tuple[int, int]) -> str:
    """The pipes on a transparent layer the size of the picture: a faint line, and while active, pulses of light
    with a bright head running along it."""
    w, h = size
    unit = max(w, h) / 1200  # line widths are designed for a picture 1200 px wide
    parts = [
        "<defs>"
        f'<filter id="g" x="-10%" y="-10%" width="120%" height="120%"><feGaussianBlur stdDeviation="{3 * unit:.2f}"/>'
        "</filter></defs>",
        "<style>.run{animation:run 2.4s linear infinite}@keyframes run{from{stroke-dashoffset:60}"
        "to{stroke-dashoffset:0}}</style>",
    ]
    for f in flows:
        color = FLOW_COLORS.get(f.kind, "#ffffff")
        pts = " ".join(f"{x / 100 * w:.1f},{y / 100 * h:.1f}" for x, y in f.points)
        common = f'points="{pts}" fill="none" stroke-linecap="round" stroke-linejoin="round"'
        parts.append(
            f'<polyline {common} stroke="{color}" stroke-opacity="{0.55 if f.active else 0.22}" '
            f'stroke-width="{3 * unit:.2f}"/>'
        )
        if f.active:
            # pathLength makes the dash pattern independent of the line's length: 5 pulses per line.
            parts.append(
                f'<polyline {common} class="run" pathLength="300" stroke="{color}" stroke-width="{9 * unit:.2f}" '
                f'stroke-dasharray="14 46" filter="url(#g)"/>'
                f'<polyline {common} class="run" pathLength="300" stroke="#ffffff" stroke-width="{2.6 * unit:.2f}" '
                f'stroke-dasharray="4 56" stroke-dashoffset="-10" style="animation-delay:0s"/>'
            )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{"".join(parts)}</svg>'
    return f"data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}"


def _marker(v: MarkerView) -> str:
    if v.max_width is not None:
        return _room_marker(v)
    values = "".join(
        f'<div style="font-family:{MONO};font-weight:700;font-size:1.05em;'
        f'color:{"rgba(255,255,255,.45)" if text == "–" else "#fff"};text-shadow:0 0 10px {v.accent}">'
        f"{html.escape(text)}</div>"
        for text in v.values
    )
    note = f'<div style="font-size:.72em;font-weight:700;color:#ffa94d">{html.escape(v.note)}</div>' if v.note else ""
    return (
        f'<div style="position:absolute;left:{v.x:g}%;top:{v.y:g}%;transform:translate(-50%,-50%);'
        "background:rgba(10,16,28,.58);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);"
        f"border:1px solid rgba(255,255,255,.16);border-left:3px solid {v.accent};border-radius:8px;"
        f"padding:.28em .65em;box-shadow:0 4px 14px rgba(0,0,0,.45),0 0 12px {v.accent}55;"
        "text-align:center;white-space:nowrap;line-height:1.2;color:#fff;"
        f'font-size:14px;font-size:clamp(10px,1.45cqw,19px);opacity:{0.6 if v.stale else 1}">'
        f'<div style="font-size:.74em;letter-spacing:.02em;color:rgba(255,255,255,.72)">{html.escape(v.label)}</div>'
        f"{values}{note}</div>"
    )


def _room_marker(v: MarkerView) -> str:
    """A compact label inside a drawn room: the name, then temperature and humidity on one line, never wider than
    the room (a long name is cut off with an ellipsis)."""
    values = " ".join(
        f'<span style="color:{"rgba(255,255,255,.45)" if text == "–" else "#fff"}">{html.escape(text)}</span>'
        for text in (t.replace(" % RV", "%") for t in v.values)
    )
    line = (
        f'<div style="font-family:{MONO};font-weight:700;overflow:hidden;text-overflow:ellipsis;'
        f'text-shadow:0 0 8px {v.accent}">{values}</div>'
        if v.values
        else ""
    )
    note = (
        f'<div style="font-size:.7em;font-weight:700;color:#ffa94d;line-height:1.1">{html.escape(v.note)}</div>'
        if v.note
        else ""
    )
    return (
        f'<div style="position:absolute;left:{v.x:g}%;top:{v.y:g}%;transform:translate(-50%,-50%);'
        f"max-width:{v.max_width * 0.92:.2f}%;box-sizing:border-box;"
        "background:rgba(10,16,28,.5);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);"
        f"border:1px solid rgba(255,255,255,.14);border-bottom:2px solid {v.accent};border-radius:6px;"
        "padding:.12em .4em;text-align:center;white-space:nowrap;line-height:1.2;color:#fff;"
        f'font-size:11px;font-size:clamp(8px,0.95cqw,13px);opacity:{0.6 if v.stale else 1}">'
        '<div style="font-size:.82em;color:rgba(255,255,255,.75);overflow:hidden;text-overflow:ellipsis">'
        f"{html.escape(v.label)}</div>{line}{note}</div>"
    )


def _chip(text: str, color: str) -> str:
    return (
        '<div style="position:absolute;left:1.6%;top:2.4%;display:flex;align-items:center;gap:.5em;'
        "background:rgba(10,16,28,.6);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);"
        "border:1px solid rgba(255,255,255,.16);border-radius:999px;padding:.3em .9em;color:#fff;"
        'font-size:14px;font-size:clamp(10px,1.4cqw,18px)">'
        f'<span style="width:.6em;height:.6em;border-radius:50%;background:{color};box-shadow:0 0 8px {color}">'
        f"</span>{html.escape(text)}</div>"
    )


def plan_html(
    image: str,
    size: tuple[int, int],
    markers: list[MarkerView],
    flows: list[FlowView] = (),
    status: tuple[str, str] | None = None,
    grid: bool = False,
) -> str:
    """The picture with flows, labels and (optionally) the status chip; ``image`` is a data: URI."""
    overlay = (
        f'<img src="{flows_svg(list(flows), size)}" alt="" style="position:absolute;inset:0;width:100%;height:100%">'
        if flows
        else ""
    )
    return (
        f'<div style="position:relative;container-type:inline-size;width:100%;font-family:{SANS};'
        "border-radius:14px;overflow:hidden;background:#070b14;"
        'box-shadow:0 12px 32px rgba(0,0,0,.35),0 0 0 1px rgba(120,170,255,.18)">'
        f'<img src="{image}" alt="Het huis" style="display:block;width:100%;height:auto">'
        f"{overlay}{_grid() if grid else ''}{''.join(_marker(v) for v in markers)}"
        f"{_chip(*status) if status else ''}</div>"
    )


def picture(plan: Plan, data_dir: Path) -> tuple[str, tuple[int, int]] | None:
    """An own picture as a data: URI with its size; None when there is none or its file is gone."""
    uri = image_uri(data_dir, plan)
    if uri is None:
        return None
    size = plan.size
    if size is None:  # saved before sizes were kept
        try:
            size = image_size(plan.image.rsplit(".", 1)[-1], (data_dir / plan.image).read_bytes())
        except OSError:
            size = None
    return uri, size or (1200, 800)


def comfort_color(temp: float | None, comfort: tuple[float, float] | None) -> str:
    """A room's tint: blue below what suits its kind, green inside it, orange to red above; violet for rooms that
    are usually not heated (garage, attic); grey without a recent temperature."""
    if temp is None:
        return "#868e96"
    if comfort is None:
        return "#b197fc"
    low, high = comfort
    if temp < low - 2:
        return "#4dabf7"
    if temp < low:
        return "#74c0fc"
    if temp <= high:
        return "#69db7c"
    if temp <= high + 2:
        return "#ffa94d"
    return "#ff6b6b"


def room_view(data: c.Data, room: Room, regs: dict[str, Register], max_age_s: float, now: float) -> MarkerView:
    """A room's label (position filled in later) from its sensor's registers."""
    temp_reg, hum_reg = regs.get("temp"), regs.get("humidity")
    temp = _fresh(data, temp_reg, max_age_s, now) if temp_reg is not None else None
    hum = _fresh(data, hum_reg, max_age_s, now) if hum_reg is not None else None
    values = []
    if temp_reg is not None:
        values.append(c.fmt(temp, temp_reg))
    if hum_reg is not None:
        values.append("–" if hum is None else f"{hum:.0f} % RV")
    color = comfort_color(temp, room.comfort) if temp_reg is not None else NO_SENSOR
    stale = bool(values) and temp is None and hum is None
    return MarkerView(0, 0, room.name, tuple(values), color, stale, humidity_note(hum))


def drawn(house: House, data: c.Data, max_age_s: float, running: bool) -> tuple[iso_house.Drawing, list[MarkerView]]:
    """The house drawn from its floors and rooms, with a label per room and per pump value."""
    now = time.time()
    sensors = data.rooms()
    floors = sorted(house.floors, key=lambda f: f.level)
    views: list[list[MarkerView]] = []
    boxes = []
    for floor in floors:
        row = [room_view(data, r, sensors.get(r.name, {}), max_age_s, now) for r in house.rooms_on(floor)]
        views.append(row)
        boxes.append(
            iso_house.FloorBox(
                floor.name,
                floor.level,
                tuple(
                    iso_house.RoomBox(r.name, r.width, v.accent, bool(v.values), r.comfort is not None)
                    for r, v in zip(house.rooms_on(floor), row, strict=True)
                ),
            )
        )
    drawing = iso_house.draw(boxes, running)
    markers = [replace(views[i][j], x=x, y=y, max_width=w) for i, j, x, y, w in drawing.rooms]
    for role, (x, y) in drawing.spots.items():
        reg = data.reg(role)
        if reg is not None:
            value = _fresh(data, reg, max_age_s, now)
            markers.append(
                MarkerView(
                    x, y, DEFAULT_LABELS.get(role, register_label(reg)), (c.fmt(value, reg),), ACCENT, value is None
                )
            )
    return drawing, markers


def house_html(
    plan: Plan, data: c.Data, data_dir: Path, max_age_s: float, grid: bool = False, house: House | None = None
) -> str | None:
    return house_view(plan, data, data_dir, max_age_s, grid, house)[0]


def house_view(
    plan: Plan, data: c.Data, data_dir: Path, max_age_s: float, grid: bool = False, house: House | None = None
) -> tuple[str | None, list[MarkerView]]:
    """Everything together, as the Huis page and the settings preview show it, with the labels shown: your own
    picture when there is one (None when its file is gone), else the house drawn from ``house``."""
    text, color, heating, hot_water = pump_state(data)
    status = (text, color) if data.has("compressor_hz") else None
    if plan.image:
        pic = picture(plan, data_dir)
        if pic is None:
            return None, []
        image, size = pic
        markers = marker_views(data, plan, max_age_s)
        return plan_html(image, size, markers, flow_views(plan, heating, hot_water), status, grid), markers
    drawing, markers = drawn(house or House(), data, max_age_s, heating or hot_water)
    flows = Plan(None, (), tuple(Flow(kind, points) for kind, points in drawing.flows))
    image = f"data:image/svg+xml;base64,{base64.b64encode(drawing.svg.encode()).decode()}"
    return plan_html(image, drawing.size, markers, flow_views(flows, heating, hot_water), status, grid), markers

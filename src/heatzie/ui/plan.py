"""Your own picture of the house with the sensors' values placed on it.

Rendered as HTML rather than SVG: the picture as an <img> and each marker as
a label positioned in percent on top of it, so labels stay on their spot at
any width. Text scales with the picture's width (container query units, with
a fixed size for browsers without them).
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass

from heatzie.plan import Marker, Plan
from heatzie.profiles import Register
from heatzie.profiles.export import sensor_code
from heatzie.profiles.roles import ROLES
from heatzie.profiles.rooms import HUMIDITY
from heatzie.ui import common as c
from heatzie.ui.house import temp_fill
from heatzie.ui.schematic import INK, LINE, MONO, MUTED, SANS

PLAIN = "#ffffff"


@dataclass(frozen=True)
class MarkerView:
    x: float
    y: float
    label: str
    values: tuple[str, ...]  # one line per value; "–" when there is no recent value
    fill: str = PLAIN
    stale: bool = False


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
        fill = temp_fill(value) if reg.role == "room_temp" and value is not None else PLAIN
        return MarkerView(
            marker.x, marker.y, marker.label or register_label(reg), (c.fmt(value, reg),), fill, value is None
        )
    regs = [r for r in data.profile.mqtt_registers if r.device == marker.key]
    if not regs:
        return None
    lines, fill, stale = [], PLAIN, True
    for reg in sorted(regs, key=lambda r: r.key == HUMIDITY):  # temperature before humidity
        value = _fresh(data, reg, max_age_s, now)
        stale = stale and value is None
        if reg.key == HUMIDITY:
            lines.append("–" if value is None else f"{value:.0f} % RV")
        else:
            lines.append(c.fmt(value, reg))
            if reg.role == "room_temp" and value is not None:
                fill = temp_fill(value)
    label = marker.label or regs[0].room or marker.key
    return MarkerView(marker.x, marker.y, label, tuple(lines), fill, stale)


def marker_views(data: c.Data, plan: Plan, max_age_s: float) -> list[MarkerView]:
    now = time.time()
    return [v for m in plan.markers if (v := marker_view(data, m, max_age_s, now)) is not None]


def _grid() -> str:
    """Lines every 10 %, numbered, to help find a position."""
    parts = []
    for i in range(10, 100, 10):
        parts.append(
            f'<div style="position:absolute;left:{i}%;top:0;bottom:0;border-left:1px dashed rgba(73,80,87,.35)">'
            f'<span style="position:absolute;top:2px;left:2px;font-size:10px;color:{MUTED}">{i}</span></div>'
            f'<div style="position:absolute;top:{i}%;left:0;right:0;border-top:1px dashed rgba(73,80,87,.35)">'
            f'<span style="position:absolute;left:2px;top:1px;font-size:10px;color:{MUTED}">{i}</span></div>'
        )
    return "".join(parts)


def _marker(v: MarkerView) -> str:
    values = "".join(
        f'<div style="font-family:{MONO};font-weight:700;color:{MUTED if text == "–" else INK}">'
        f"{html.escape(text)}</div>"
        for text in v.values
    )
    return (
        f'<div style="position:absolute;left:{v.x:g}%;top:{v.y:g}%;transform:translate(-50%,-50%);'
        f"background:{v.fill};border:1px solid {LINE};border-radius:6px;padding:.25em .6em;"
        "box-shadow:0 1px 3px rgba(0,0,0,.18);text-align:center;white-space:nowrap;line-height:1.25;"
        f'font-size:14px;font-size:clamp(11px,1.7cqw,20px);opacity:{0.75 if v.stale else 1}">'
        f'<div style="font-size:.78em;color:{MUTED}">{html.escape(v.label)}</div>{values}</div>'
    )


def plan_html(image_uri: str, markers: list[MarkerView], grid: bool = False) -> str:
    return (
        f'<div style="position:relative;container-type:inline-size;width:100%;font-family:{SANS}">'
        f'<img src="{image_uri}" alt="Plaat van het huis" style="display:block;width:100%;height:auto">'
        f"{_grid() if grid else ''}{''.join(_marker(v) for v in markers)}</div>"
    )

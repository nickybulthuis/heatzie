"""Huis: temperature and humidity per room, where in the house it is warmer or colder, and over time.

Room sensors come from MQTT (role ``room_temp`` and ``room_humidity``,
grouped by ``room``; chosen on Instellingen, where each room also gets a floor
and a side, see ``heatzie.layout``). At the top what the heat pump delivers
(outdoor, supply and return); then the house in cross-section, floors stacked
under the roof and front and back side by side, every room tinted by its
temperature, with the mean per floor, per side and of the whole house; how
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
    Layout,
    effective_layout,
    floor_means,
    mean,
)
from heatzie.profiles import Register
from heatzie.ui import common as c
from heatzie.ui.schematic import MONO
from heatzie.ui.views.now import status_line

# One colour per room, the same in every chart; one per floor, top to bottom from warm to cool.
ROOM_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#ae3ec9", "#e67700", "#0c8599", "#c2255c", "#5c940d", "#495057"]
FLOOR_COLORS = ["#ae3ec9", "#c2255c", "#e8590c", "#f08c00", "#2f9e44", "#1971c2", "#495057"]  # top floor first
HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark
UNPLACED = "Niet ingedeeld"

# (upper limit, background, border, text): cold blue to hot red; grey without a value.
BANDS = (
    (17.0, "#e7f5ff", "#a5d8ff", "#1864ab"),
    (19.0, "#e3fafc", "#99e9f2", "#0b7285"),
    (22.5, "#ebfbee", "#b2f2bb", "#2b8a3e"),
    (24.0, "#fff4e6", "#ffd8a8", "#d9480f"),
    (99.0, "#fff5f5", "#ffc9c9", "#c92a2a"),
)
NO_VALUE = ("#f8f9fa", "#dee2e6", "#868e96")


def band(temp: float | None) -> tuple[str, str, str]:
    """(background, border, text) of a room card by temperature."""
    if temp is None:
        return NO_VALUE
    return next(b[1:] for b in BANDS if temp < b[0])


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


def card(room: RoomNow, fill: bool = False) -> str:
    """A room's card, tinted by its temperature: name, temperature with its trend, humidity on a small bar with
    the healthy 40-60 % band. With ``fill`` it is a room in the house picture: no frame of its own, it grows to
    share its part of the floor with the rooms beside it."""
    bg, border, ink = band(room.temp)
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


CARD_W, CARD_H, GAP = 178, 96, 8  # px: every card is this size
MAX_PER_LANE = 3  # rooms side by side per side of a floor before they wrap
WALL, INNER_WALL, SLAB = 6, 3, 5  # px: outer walls, the wall between the sides, the floors
INK = "#495057"  # walls, floors and roof edge


def floor_color(floor: str, layout: Layout) -> str:
    order = layout.floor_order()
    return FLOOR_COLORS[order.index(floor) % len(FLOOR_COLORS)] if floor in order else "#ced4da"


def total_box(what: str, value: float | None, whole: bool = False) -> str:
    """A mean beside the picture: what it is the mean of, small, and the value in the colour of its temperature.
    Nothing without a value."""
    if value is None:
        return ""
    size = "1.35rem" if whole else "1.05rem"
    return (
        '<div style="line-height:1.25"><div style="font-size:.74rem;color:#868e96">'
        f"{html.escape(what)}</div>"
        f'<div style="font-family:{MONO};font-weight:700;font-size:{size};color:{temp_color(value)};'
        f'white-space:nowrap">{_num(value)} °C</div></div>'
    )


def roof(whole: float | None) -> str:
    """A pitched roof with a chimney, the mean of the whole house in the gable."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40" preserveAspectRatio="none">'
        f'<rect x="74" y="5" width="7" height="22" fill="#ced4da" stroke="{INK}" stroke-width="3" '
        'vector-effect="non-scaling-stroke"/>'
        f'<polygon points="1,39 50,2 99,39" fill="#e9ecef" stroke="{INK}" stroke-width="5" '
        'stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>'
    )
    # As an <img>: st.html strips inline SVG.
    img = (
        f'<img alt="dak" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}" '
        'style="position:absolute;inset:0;width:100%;height:100%">'
    )
    inside = (
        '<div style="position:absolute;left:0;right:0;bottom:12px;display:flex;justify-content:center">'
        f"{total_box('hele huis', whole, whole=True)}</div>"
    )
    return f'<div style="position:relative;height:120px;margin:0 -{WALL + 14}px">{img}{inside}</div>'


def house_grid(rooms: list[RoomNow], layout: Layout, outdoor: float | None = None) -> str:
    """The house in cross-section: a roof with the mean of the whole house, the floors stacked top to bottom
    with their name on the left and their mean on the right, the groups (front and back) as parts split by a
    wall with their name and mean under the ground, and every room as a part of its floor tinted by its
    temperature. Rooms without a floor come after the picture. Without floors or groups set, cards in a row."""
    by_floor: dict[str, dict[str, list[RoomNow]]] = {}
    for r in rooms:
        place = layout.place(r.name)
        by_floor.setdefault(place.floor or UNPLACED, {}).setdefault(place.group or "", []).append(r)
    loose = [r for side in by_floor.pop(UNPLACED, {}).values() for r in side]
    plain = f'<div style="display:flex;flex-wrap:wrap;gap:{GAP}px">{"".join(card(r) for r in loose)}</div>'
    if not by_floor:  # nothing placed yet
        return plain
    lanes = [x for x in layout.group_order() if any(x in sides for sides in by_floor.values())]
    if any("" in sides for sides in by_floor.values()) or not lanes:
        lanes.append("")
    floors = [f for f in layout.floor_order() if f in by_floor]
    placed = [r for sides in by_floor.values() for side in sides.values() for r in side]
    means = floor_means({r.name: r.temp for r in placed}, layout)
    lane_means = {
        lane: mean([r.temp for r in placed if r.temp is not None and (layout.place(r.name).group or "") == lane])
        for lane in lanes
    }
    # A side is as wide as the most rooms it holds on any floor (at most MAX_PER_LANE), so the walls line up.
    widths = []
    for lane in lanes:
        n = min(MAX_PER_LANE, max(len(sides.get(lane, [])) for sides in by_floor.values()) or 1)
        widths.append(n * CARD_W + (n - 1) * 2)
    n_lanes = len(lanes)
    right = n_lanes + 2  # the column with the mean per floor
    cols = "150px " + " ".join(f"{w}px" for w in widths) + " 170px"
    cells = []
    if outdoor is not None:
        cells.append(
            '<div style="grid-row:1;grid-column:1;align-self:end;padding:0 0 .6rem .2rem">'
            f"{total_box('buiten', outdoor)}</div>"
        )
    cells.append(
        f'<div style="grid-row:1;grid-column:2/{right}">{roof(mean([r.temp for r in placed if r.temp is not None]))}'
        "</div>"
    )
    for i, floor in enumerate(floors):
        row = i + 2
        cells.append(
            f'<div style="grid-row:{row};grid-column:1;align-self:stretch;display:flex;align-items:center;'
            f"justify-content:flex-end;gap:.6rem;padding-right:.8rem;font-weight:600;font-size:.9rem;"
            f'color:#343a40;text-align:right">{html.escape(floor)}<span style="width:4px;align-self:stretch;'
            f'background:{floor_color(floor, layout)};border-radius:2px"></span></div>'
        )
        for j, lane in enumerate(lanes):
            side = by_floor[floor].get(lane, [])
            walls = [f"border-top:{SLAB}px solid {INK}"]
            walls.append(f"border-left:{WALL if j == 0 else INNER_WALL}px solid {INK}")
            if j == n_lanes - 1:
                walls.append(f"border-right:{WALL}px solid {INK}")
            inside = "".join(card(r, fill=True) for r in side)
            empty = "" if side else "background:repeating-linear-gradient(135deg,#f8f9fa 0 8px,#f1f3f5 8px 16px);"
            cells.append(
                f'<div style="grid-row:{row};grid-column:{j + 2};display:flex;flex-wrap:wrap;gap:2px;'
                f'background:#adb5bd;min-height:{CARD_H}px;{empty}{";".join(walls)}">{inside}</div>'
            )
        cells.append(
            f'<div style="grid-row:{row};grid-column:{right};align-self:center;padding-left:1.2rem">'
            f"{total_box(f'gem. {floor.lower()}', means.get(floor))}</div>"
        )
    ground = len(floors) + 2
    cells.append(  # the ground floor's slab, and the ground the house stands on
        f'<div style="grid-row:{ground};grid-column:2/{right};margin:0 -{WALL + 30}px;height:14px;'
        f"border-top:{SLAB}px solid {INK};"
        'background:linear-gradient(#8ce99a 0 5px,#d8c3a5 5px);border-radius:0 0 6px 6px"></div>'
    )
    for j, lane in enumerate(lanes):
        name = html.escape(lane) if lane else "Overig"
        cells.append(
            f'<div style="grid-row:{ground + 1};grid-column:{j + 2};display:flex;flex-direction:column;'
            'align-items:center;padding-top:.5rem">'
            '<div style="font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;color:#495057;'
            f'font-weight:600">{name}</div>'
            f"{total_box(f'gem. {name.lower()}', lane_means[lane]) if n_lanes > 1 else ''}</div>"
        )
    picture = (
        '<div style="overflow-x:auto;padding:0 40px"><div style="display:inline-grid;'
        f"grid-template-columns:{cols};row-gap:0;"
        f'font-family:Source Sans Pro,sans-serif">{"".join(cells)}</div></div>'
    )
    if loose:
        picture += (
            '<div style="margin-top:1rem;font-size:.82rem;color:#868e96">Niet ingedeeld</div>'
            f'<div style="margin-top:.3rem">{plain}</div>'
        )
    return picture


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
    outdoor_reg = data.reg("outdoor_temp")
    outdoor = _fresh(data, outdoor_reg, max_age, time.time()) if outdoor_reg is not None else None
    st.html(house_grid(rooms, layout, outdoor))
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
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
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
    if not temp_df.empty and layout.configured:
        floor_chart(data, floor_series(temp_df, layout), since, layout)
    if not temp_df.empty:
        temperature_chart(data, temp_df, colors, since)
    if not hum_df.empty:
        humidity_chart(hum_df, colors)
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


def floor_chart(data: c.Data, df: pd.DataFrame, since: int, layout: Layout) -> None:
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
    fig.update_yaxes(title_text="verdieping (°C)", secondary_y=False)
    if not flows.empty:
        fig.update_yaxes(title_text="aanvoer en retour (°C)", secondary_y=True, showgrid=False)
    c.show(c.layout(fig, height=340, title="Temperatuur per verdieping"))
    st.caption(
        "Gemiddelde van de kamers per verdieping, per kwartier"
        + ("; gestippeld aanvoer en retour van de warmtepomp." if not flows.empty else ".")
    )


def temperature_chart(data: c.Data, df: pd.DataFrame, colors: dict[str, str], since: int) -> None:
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
    fig.update_yaxes(title_text="kamer (°C)", secondary_y=False)
    c.show(c.layout(fig, height=380, title="Temperatuur per kamer"))


def humidity_chart(df: pd.DataFrame, colors: dict[str, str]) -> None:
    fig = go.Figure()
    fig.add_hrect(y0=40, y1=60, fillcolor=c.COLORS["outdoor"], opacity=0.07, line_width=0, layer="below")
    for name in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df[name], name=name, line=dict(color=colors[name], width=2)))
    c.hline(fig, HUMID, f"{HUMID:.0f} %", "#e8590c")
    c.hline(fig, DRY, f"{DRY:.0f} %", c.COLORS["return"])
    fig.update_yaxes(title_text="relatieve luchtvochtigheid (%)")
    c.show(c.layout(fig, height=320, title="Luchtvochtigheid per kamer"))
    st.caption(
        "Groen: 40–60 %, prettig en gezond. Boven 65 % groeit schimmel makkelijker, onder 35 % is de lucht droog."
    )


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
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

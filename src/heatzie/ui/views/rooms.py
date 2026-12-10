"""Kamers: temperature and humidity per room, now and over time.

Room sensors come from Zigbee2MQTT (role ``room_temp`` and ``room_humidity``,
grouped by ``room``; chosen on Instellingen). At the top a card per room with
its latest values, coloured by temperature; below, their history against the
outdoor temperature and the compressor, and a summary per room.
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.profiles import Register
from heatzie.ui import common as c
from heatzie.ui.schematic import MONO

# One colour per room, the same in every chart.
ROOM_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#ae3ec9", "#e67700", "#0c8599", "#c2255c", "#5c940d", "#495057"]
HUMID, DRY = 65.0, 35.0  # relative humidity outside 35-65 % gets a remark
PER_ROW = 4


def temp_color(temp: float | None) -> str:
    """Colour of a room temperature: blue when cool, green when comfortable, orange to red when warm."""
    if temp is None:
        return "#adb5bd"
    for limit, color in ((17.0, "#1c7ed6"), (19.0, "#4dabf7"), (22.5, "#2f9e44"), (24.0, "#f08c00")):
        if temp < limit:
            return color
    return "#e03131"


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
    temp: str | None  # None without a temperature sensor, "–" without a recent value
    humidity: str | None
    color: str
    note: str = ""
    stale: bool = False


def _fresh(data: c.Data, reg: Register | None, max_age_s: float, now: float) -> float | None:
    if reg is None:
        return None
    ts, value = data.reg_value(reg)
    return value if ts is not None and value is not None and now - ts <= max_age_s else None


def rooms_now(data: c.Data, max_age_s: float, now: float | None = None) -> list[RoomNow]:
    """The latest values per room, in profile order; values older than ``max_age_s`` count as missing."""
    now = time.time() if now is None else now
    out = []
    for name, regs in data.rooms().items():
        t_reg, h_reg = regs.get("temp"), regs.get("humidity")
        temp, hum = _fresh(data, t_reg, max_age_s, now), _fresh(data, h_reg, max_age_s, now)
        out.append(
            RoomNow(
                name,
                c.fmt(temp, t_reg) if t_reg is not None else None,
                ("–" if hum is None else f"{hum:.0f} %") if h_reg is not None else None,
                temp_color(temp),
                humidity_note(hum),
                temp is None and hum is None,
            )
        )
    return out


def card(room: RoomNow) -> str:
    """A room's card: name, temperature large in its colour, humidity with a note."""
    muted = "#868e96"
    temp = (
        f'<div style="font-family:{MONO};font-size:clamp(1.15rem,2.3vw,1.9rem);font-weight:700;white-space:nowrap;'
        f'color:{room.color};line-height:1.15">'
        f"{room.temp}</div>"
        if room.temp is not None
        else ""
    )
    hum = ""
    if room.humidity is not None:
        note = f' <span style="color:#e8590c;font-weight:700">· {room.note}</span>' if room.note else ""
        hum = (
            f'<div style="color:{muted if room.humidity == "–" else "inherit"}">💧 '
            f'<span style="font-family:{MONO}">{room.humidity}</span> RV{note}</div>'
        )
    return (
        f'<div style="border:1px solid #dee2e6;border-left:5px solid {room.color};border-radius:10px;'
        f'padding:.6rem .9rem;opacity:{0.55 if room.stale else 1}">'
        f'<div style="font-weight:600">{html.escape(room.name)}</div>{temp}{hum}</div>'
    )


def render() -> None:
    st.header("Kamers")
    if not c.Data.load().rooms():
        from heatzie.ui.pages import SETTINGS  # late: pages imports the views

        st.info(
            "Nog geen kamersensoren. Stel op de pagina Instellingen de MQTT-broker van Zigbee2MQTT in en kies welke "
            "sensoren je wilt bijhouden."
        )
        st.page_link(SETTINGS, label="Naar Instellingen", icon=":material/arrow_forward:")
        return
    live()
    _, since, _, _ = c.period_picker("rooms_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    history(since)


@st.fragment(run_every=c.refresh_s())
def live() -> None:
    data = c.Data.load()
    s = c.settings()
    rooms = rooms_now(data, max(s.mqtt_max_age_s, 3 * s.poll_interval))
    for start in range(0, len(rooms), PER_ROW):
        cols = st.columns(PER_ROW)
        for col, room in zip(cols, rooms[start : start + PER_ROW], strict=False):
            col.html(card(room))
    stale = [r.name for r in rooms if r.stale]
    if stale:
        st.caption("Geen recente meting van: " + ", ".join(stale) + ". Is de batterij leeg of de sensor buiten bereik?")
    humid = [f"{r.name} ({r.humidity})" for r in rooms if r.note == "vochtig"]
    if humid:
        st.caption(
            f"Boven {HUMID:.0f} % luchtvochtigheid: {', '.join(humid)}. Na douchen of koken is dat normaal; blijft het "
            "zo, dan is ventileren nodig tegen schimmel."
        )


def history(since: int) -> None:
    data = c.Data.load()
    rooms = data.rooms()
    temps = {name: regs["temp"] for name, regs in rooms.items() if "temp" in regs}
    hums = {name: regs["humidity"] for name, regs in rooms.items() if "humidity" in regs}
    colors = {name: ROOM_COLORS[i % len(ROOM_COLORS)] for i, name in enumerate(rooms)}
    temp_df = a.thin(data.reg_series(temps, since))
    hum_df = a.thin(data.reg_series(hums, since))
    if temp_df.empty and hum_df.empty:
        st.info("Nog geen metingen in deze periode.")
        return
    if not temp_df.empty:
        temperature_chart(data, temp_df, colors, since)
    if not hum_df.empty:
        humidity_chart(hum_df, colors)
    summary(temps, hums, data, since)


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


def summary(temps: dict[str, Register], hums: dict[str, Register], data: c.Data, since: int) -> None:
    rows = []
    temp_df = data.reg_series(temps, since)
    hum_df = data.reg_series(hums, since)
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

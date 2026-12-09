"""Kamers: temperature and humidity per room, with the house schematic and the heat pump beside it.

With a picture of your own house (Instellingen → Plaat van het huis), that picture with the sensors placed on
it replaces the drawn schematic.

Room sensors come from Zigbee2MQTT (role ``room_temp`` and ``room_humidity``,
grouped by ``room``); they are set up on the Instellingen page.
"""

from __future__ import annotations

import base64
import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.plan import image_uri, load_plan
from heatzie.profiles import Register
from heatzie.ui import common as c
from heatzie.ui.house import DRY, HUMID, RoomView, house_svg
from heatzie.ui.plan import marker_views, plan_html

# One colour per room, the same in every chart.
ROOM_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#ae3ec9", "#e67700", "#0c8599", "#c2255c", "#5c940d", "#495057"]
HOUSE_MAX_WIDTH = 900


def render() -> None:
    st.header("Kamers")
    data = c.Data.load()
    has_plan = image_uri(c.settings().data_dir, load_plan(c.settings().data_dir)) is not None
    if not data.rooms() and not has_plan:
        st.info(
            "Nog geen kamersensoren. Stel op de pagina Instellingen de MQTT-broker van Zigbee2MQTT in en kies "
            "welke sensoren bij welke kamer horen."
        )
        from heatzie.ui.pages import SETTINGS  # late: pages imports the views

        st.page_link(SETTINGS, label="Kamersensoren instellen", icon=":material/arrow_forward:")
        return
    live()
    if not data.rooms():
        return
    _, since, _, _ = c.period_picker("rooms_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    history(since)


def room_views(data: c.Data, max_age_s: float) -> list[RoomView]:
    now = time.time()
    views = []
    for i, (name, regs) in enumerate(data.rooms().items()):
        texts: dict[str, str] = {}
        values: dict[str, float | None] = {}
        for kind in ("temp", "humidity"):
            reg = regs.get(kind)
            if reg is None:
                texts[kind], values[kind] = "", None
                continue
            ts, value = data.reg_value(reg)
            fresh = ts is not None and value is not None and now - ts <= max_age_s
            values[kind] = value if fresh else None
            if not fresh or value is None:
                texts[kind] = "–"
            else:
                texts[kind] = c.fmt(value, reg) if kind == "temp" else f"{value:.0f} %"
        views.append(
            RoomView(name, values["temp"], texts["temp"] or "–", values["humidity"], texts["humidity"], i == 0)
        )
    return views


@st.fragment(run_every=c.refresh_s())
def live() -> None:
    data = c.Data.load()
    s = c.settings()
    max_age = max(s.mqtt_max_age_s, 3 * s.poll_interval)
    plan = load_plan(s.data_dir)
    uri = image_uri(s.data_dir, plan)
    if uri is not None:
        markers = marker_views(data, plan, max_age)
        st.html(plan_html(uri, markers))
        if not markers:
            st.caption("Nog geen sensoren op de plaat: zet ze neer op de pagina Instellingen.")
        stale = [m.label for m in markers if m.stale]
        if stale:
            st.caption("Geen recente meting van: " + ", ".join(stale) + ".")
        return
    views = room_views(data, max_age)
    svg = base64.b64encode(house_svg(views, data).encode()).decode()
    st.html(
        f'<img src="data:image/svg+xml;base64,{svg}" alt="Huis met kamers en warmtepomp" '
        f'style="width:100%;max-width:{HOUSE_MAX_WIDTH}px;height:auto">'
    )
    stale = [v.name for v in views if v.temp is None and (v.humidity is None)]
    if stale:
        st.caption("Geen recente meting van: " + ", ".join(stale) + ". Is de batterij leeg of de sensor buiten bereik?")
    notes = [f"{v.name} ({v.humidity_text})" for v in views if v.humidity is not None and v.humidity > HUMID]
    if notes:
        st.caption(
            f"Boven {HUMID:.0f} % luchtvochtigheid: {', '.join(notes)}. Na douchen of koken is dat normaal; blijft het "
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

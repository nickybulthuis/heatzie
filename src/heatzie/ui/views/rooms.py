"""Huis: the house with the heat pump and every sensor on it, and temperature and humidity per room.

The picture is the built-in isometric house or your own (Instellingen → Plaat
van het huis), with live values, flowing pipes and the pump's state on it
(``heatzie.ui.plan``). Room sensors come from Zigbee2MQTT (role ``room_temp``
and ``room_humidity``, grouped by ``room``); with them, their history follows.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.plan import Plan, load_plan
from heatzie.profiles import Register
from heatzie.ui import common as c
from heatzie.ui.plan import DRY, HUMID, effective, house_html, marker_views

# One colour per room, the same in every chart.
ROOM_COLORS = ["#d9480f", "#1971c2", "#2f9e44", "#ae3ec9", "#e67700", "#0c8599", "#c2255c", "#5c940d", "#495057"]


def render() -> None:
    st.header("Huis")
    live()
    if not c.Data.load().rooms():
        from heatzie.ui.pages import SETTINGS  # late: pages imports the views

        st.caption(
            "Nog geen kamersensoren. Stel op de pagina Instellingen de MQTT-broker van Zigbee2MQTT in en kies welke "
            "sensoren je wilt bijhouden; daar kun je ook een eigen plaat van je huis uploaden."
        )
        st.page_link(SETTINGS, label="Naar Instellingen", icon=":material/arrow_forward:")
        return
    _, since, _, _ = c.period_picker("rooms_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    history(since)


@st.fragment(run_every=c.refresh_s())
def live() -> None:
    data = c.Data.load()
    s = c.settings()
    max_age = max(s.mqtt_max_age_s, 3 * s.poll_interval)
    plan = load_plan(s.data_dir)
    page = house_html(plan, data, s.data_dir, max_age)
    if page is None:
        st.warning("De eigen plaat van het huis is niet meer te vinden. Upload hem opnieuw op de pagina Instellingen.")
        page = house_html(Plan(), data, s.data_dir, max_age)
    st.html(page)
    shown = effective(plan, data)
    views = marker_views(data, shown, max_age)
    stale = [v.label for v in views if v.stale]
    if stale:
        st.caption("Geen recente meting van: " + ", ".join(stale) + ". Is de batterij leeg of de sensor buiten bereik?")
    humid = [f"{v.label} ({v.values[-1]})" for v in views if v.note == "vochtig"]
    if humid:
        st.caption(
            f"Boven {HUMID:.0f} % luchtvochtigheid: {', '.join(humid)}. Na douchen of koken is dat normaal; blijft het "
            "zo, dan is ventileren nodig tegen schimmel."
        )
    if plan.image is None and not plan.configured:
        placed = {m.target for m in shown.markers}
        missing = [d for d in dict.fromkeys(r.device for r in data.profile.mqtt_registers) if f"mqtt:{d}" not in placed]
        if missing:
            st.caption(
                "Niet alle sensoren passen op de standaardplaat: " + ", ".join(missing) + ". Zet ze zelf neer op de "
                "pagina Instellingen."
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

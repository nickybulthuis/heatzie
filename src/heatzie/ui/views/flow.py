"""Aanvoer en retour: the temperature difference over the heat pump (ΔT) with the circulation pump speed.

The ΔT says how much heat the water picks up per litre. Too small a ΔT at a
high pump speed means more flow than needed (pump energy, higher return);
too large a ΔT means too little flow, which pushes the supply temperature and
the compressor up. Without a flow meter this page shows no heat in kW; that
would need flow and ΔT together.

The ΔT is taken over the heat pump itself where the profile has sensors there
(condenser out and in, BT12/BT3 on a NIBE split): the supply and return of the
heating sit behind the three-way valve and see no flow during a hot water charge.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie import events as ev
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro
from heatzie.ui.schematic import pump_role

HEATING = ("verwarming", "warm water")  # purposes during which the compressor heats water
HZ_BIN = 10  # compressor frequency bins for the ΔT-per-frequency chart
OVER_PUMP = ("condenser_temp", "outdoor_unit_return_temp")  # water out of and into the heat pump
HEATING_SIDE = ("supply_temp", "return_temp")  # supply and return of the heating, after the three-way valve


def pair(data: c.Data) -> tuple[str, str]:
    """The roles to take the ΔT over: the heat pump's own water in and out when the profile has them."""
    return OVER_PUMP if data.has(*OVER_PUMP) else HEATING_SIDE


def render() -> None:
    st.header("Aanvoer en retour")
    intro(
        "Aanvoer is het warme water dat naar de verwarming gaat, retour het afgekoelde water dat terugkomt. Het "
        "verschil "
        "(ΔT) laat zien of er genoeg water rondgepompt wordt: dat bepaalt mee hoe warm de aanvoer moet en hoe hard de "
        "compressor moet werken.",
        "- Een **kleine ΔT** bij een hoge pompsnelheid betekent meer debiet (water per minuut) dan nodig: dat kost "
        "pompstroom en geeft een warmere retour.\n"
        "- Een **grote ΔT** betekent te weinig debiet: om dezelfde warmte kwijt te raken moeten aanvoertemperatuur en "
        "compressor omhoog.\n\n"
        "Alleen tijden waarin de compressor draait tellen mee; ontdooiingen zijn weggelaten.",
    )
    data = c.Data.load()
    if not data.has(*pair(data)):
        st.info("Hiervoor zijn aanvoer- en retourtemperatuur nodig; deze pomp levert ze niet.")
        c.missing_note(data, "supply_temp", "return_temp")
        return
    _, since, _, _ = c.period_picker("flow_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    live(since)


def frame(data: c.Data, since: int) -> pd.DataFrame:
    """Samples with ΔT and a purpose per sample (heating, hot water, off), defrosts left out."""
    pump = pump_role(data)
    hot, cold = pair(data)
    df = data.series([hot, cold, pump, "compressor_hz"], since)
    if df.empty or hot not in df or cold not in df:
        return pd.DataFrame()
    # One column name for either pump and either pair of sensors.
    df = df.rename(columns={pump: "pump_speed", hot: "supply_temp", cold: "return_temp"})
    df = df.dropna(subset=["supply_temp", "return_temp"])
    df["delta_t"] = df["supply_temp"] - df["return_temp"]
    running = df["compressor_hz"] > 0 if "compressor_hz" in df else pd.Series(True, index=df.index)
    purpose = pd.Series("verwarming", index=df.index).where(running, "uit")
    if data.has("priority"):
        start, end = df.index[0], pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
        hw = ev.state_spans(data.changes("priority", since), start, end, lambda v: v == ev.PRIO_HOT_WATER)
        purpose = purpose.mask(running & a.in_spans(df.index, hw), "warm water")
    defrost = data.events(ev.DEFROST_ESTIMATE, since)
    if data.has("defrosting"):
        start, end = df.index[0], pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
        defrost = ev.state_spans(data.changes("defrosting", since), start, end, lambda v: v >= 1)
    purpose = purpose.mask(a.in_spans(df.index, defrost), "ontdooien")
    df["purpose"] = purpose
    return df


def pump_name(role: str) -> str:
    return "Laadpomp" if role == "charge_pump_speed" else "Circulatiepomp"


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    df = frame(data, since)
    hot, cold = pair(data)
    supply, ret = data.value(hot), data.value(cold)
    col = st.columns(4)
    if (hot, cold) == OVER_PUMP:
        col[0].metric(data.label(hot, "Uit de warmtepomp"), data.text(hot), help=HELP["condenser_temp"])
        col[1].metric(data.label(cold, "In de warmtepomp"), data.text(cold), help=HELP["outdoor_unit_return_temp"])
    else:
        col[0].metric(data.label(hot, "Aanvoer"), data.text(hot), help=HELP["supply_temp"])
        col[1].metric(data.label(cold, "Retour"), data.text(cold), help=HELP["return_temp"])
    col[2].metric("ΔT nu", "–" if supply is None or ret is None else f"{c.nl(supply - ret)} K", help=HELP["delta_t"])
    pump = pump_role(data)
    if data.has(pump):
        col[3].metric(data.label(pump, pump_name(pump)), data.text(pump), help=HELP[pump])
    if df.empty:
        st.info("Nog geen gegevens in deze periode.")
        return

    on = df[df["purpose"].isin(HEATING)]
    if not on.empty:
        sub = st.columns(2)
        for i, purpose in enumerate(("verwarming", "warm water")):
            sel = on.loc[on["purpose"] == purpose, "delta_t"]
            if not sel.empty:
                sub[i].metric(
                    f"Mediaan ΔT {purpose}",
                    f"{c.nl(sel.median())} K",
                    help="De middelste waarde van de ΔT over de gekozen periode, alleen terwijl de compressor "
                    "draait voor dit doel.",
                )
    # ΔT only while the compressor heats: off and defrosting would only add noise and dips below zero.
    plot = df.drop(columns="purpose").assign(delta_t=df["delta_t"].where(df["purpose"].isin(HEATING)))
    if (hot, cold) == OVER_PUMP:
        st.caption(
            f"ΔT over de warmtepomp zelf: {data.label(hot, 'water uit')} min {data.label(cold, 'water in')}. "
            "Aanvoer en retour van de verwarming zitten achter de 3-wegklep en zien tijdens een warmwaterlading "
            "geen stroming."
        )
    timeline(data, a.thin(plot), df, data.marks(since))
    by_frequency(on)
    c.missing_note(data, pump, "compressor_hz", "priority")


def timeline(data: c.Data, thin: pd.DataFrame, df: pd.DataFrame, marks: pd.DataFrame) -> None:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Scatter(x=thin.index, y=thin["delta_t"], name="ΔT (compressor aan)", line=dict(color=c.COLORS["dm"]))
    )
    if "pump_speed" in thin:
        fig.add_trace(
            go.Scatter(
                x=thin.index,
                y=thin["pump_speed"],
                name=data.label(pump_role(data), pump_name(pump_role(data))),
                line=dict(color=c.COLORS["return"], shape="hv", width=1),
            ),
            secondary_y=True,
        )
        fig.update_yaxes(title_text="%", secondary_y=True, showgrid=False, rangemode="tozero")
    hw = a.runs(df["purpose"] == "warm water", c.max_gap_s())
    c.shade(fig, hw.tail(200), c.COLORS["dhw"], "warm water")
    fig.update_yaxes(title_text="K", secondary_y=False)
    c.mark(fig, marks)
    c.show(c.layout(fig, height=360, title="ΔT en circulatiepomp"))
    st.caption("ΔT alleen terwijl de compressor draait; roze vlakken zijn warmwaterladingen.")


def by_frequency(on: pd.DataFrame) -> None:
    """Median ΔT per compressor frequency band, heating and hot water apart."""
    if on.empty or "compressor_hz" not in on:
        return
    fig = go.Figure()
    for purpose, color in (("verwarming", c.COLORS["hz"]), ("warm water", c.COLORS["dhw"])):
        sel = on[on["purpose"] == purpose]
        if sel.empty:
            continue
        bins = (sel["compressor_hz"] // HZ_BIN * HZ_BIN).astype(int)
        grouped = sel.groupby(bins)
        median = grouped["delta_t"].median()[grouped.size() >= 3]
        if median.empty:
            continue
        labels = [f"{b}–{b + HZ_BIN}" for b in median.index]
        fig.add_trace(go.Bar(x=labels, y=median, name=purpose, marker_color=color))
        if "pump_speed" in sel:
            pump = grouped["pump_speed"].median()[median.index]
            fig.add_trace(
                go.Scatter(
                    x=labels,
                    y=pump,
                    name=f"pomp bij {purpose}",
                    yaxis="y2",
                    mode="lines+markers",
                    line=dict(color=color, dash="dot"),
                )
            )
    if not fig.data:
        return
    fig.update_xaxes(title_text="compressorfrequentie (Hz)")
    fig.update_yaxes(title_text="ΔT (K)", rangemode="tozero")
    c.show(
        c.layout(
            fig,
            height=320,
            title="ΔT per compressorfrequentie",
            barmode="group",
            yaxis2=dict(overlaying="y", side="right", showgrid=False, title="pomp (%)", rangemode="tozero"),
            # Below the x axis title.
            legend=dict(orientation="h", yanchor="top", y=-0.3, x=0.5, xanchor="center"),
        )
    )
    st.caption(
        "Met meer compressorvermogen hoort de ΔT op te lopen, of de pomp sneller te draaien. Blijft de ΔT laag terwijl "
        "de pomp hard draait, dan is er meer debiet dan nodig."
    )

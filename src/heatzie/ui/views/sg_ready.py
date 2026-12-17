"""SG Ready: current mode, the two input contacts and the history."""

from __future__ import annotations

import time

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

STATE_COLORS = {"Normaal": "#adb5bd", "Blokkering": "#e03131", "Laag tarief": "#2f9e44", "Overcapaciteit": "#1971c2"}

EXPLANATION = pd.DataFrame(
    [
        ("Normaal", "open", "open", "Normale werking"),
        ("Blokkering", "dicht", "open", "Compressor en bijverwarming geblokkeerd"),
        ("Laag tarief", "open", "dicht", "Goedkope stroom: hogere setpoints"),
        ("Overcapaciteit", "dicht", "dicht", "Stroom over: maximaal opwarmen"),
    ],
    columns=["Stand", "Ingang A", "Ingang B", "Betekenis"],
)
EXPLANATION_HELP = {
    "Stand": "De naam van de SG Ready-stand.",
    "Ingang A": "Het eerste contact (A): open of dicht. Een energiemanagementsysteem of relais schakelt het.",
    "Ingang B": "Het tweede contact (B): open of dicht.",
    "Betekenis": "Wat de pomp in deze stand doet.",
}


def render() -> None:
    st.header("SG Ready")
    intro(
        "Met SG Ready kan een energiemanagementsysteem de pomp laten weten dat stroom duur, goedkoop of over is. "
        "Hier zie je in welke stand de pomp staat en hoe lang hij in elke stand stond.",
        HELP["sg_ready"],
    )
    data = c.Data.load()
    if not data.has("sg_ready_state"):
        st.info(
            "De SG Ready-stand is bij deze pomp niet als register gevonden. "
            "Of die leesbaar is, hangt af van de firmware; controleer de registerexport van de pomp."
        )
        return
    _, since, _, _ = c.period_picker("sg_period", ["24 uur", "7 dagen", "30 dagen"], "7 dagen")
    live(since)
    with st.expander("Wat betekenen de standen?"):
        c.table(EXPLANATION, help=EXPLANATION_HELP, hide_index=True, width="stretch")
        st.caption("De ingangen A en B zijn potentiaalvrije contacten, in te stellen in menu 7.4 van de pomp.")


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    reg = data.reg("sg_ready_state")
    col = st.columns(3)
    col[0].metric("Huidige stand", data.text("sg_ready_state"), help=HELP["sg_ready"])
    col[1].metric("Ingang A", data.text("sg_ready_input_a"), help="Eerste SG Ready-contact: open of dicht.")
    col[2].metric("Ingang B", data.text("sg_ready_input_b"), help="Tweede SG Ready-contact: open of dicht.")

    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    intervals = a.intervals_from_changes(data.changes("sg_ready_state", since), start, end)
    if intervals.empty:
        st.info("Nog geen historie in deze periode.")
        return
    intervals["Stand"] = intervals["value"].map(lambda v: c.fmt(v, reg))

    fig = px.timeline(
        intervals, x_start="start", x_end="end", y="Stand", color="Stand", color_discrete_map=STATE_COLORS
    )
    fig.update_yaxes(title=None, categoryorder="array", categoryarray=list(STATE_COLORS)[::-1])
    fig.update_layout(showlegend=False)
    c.show(c.layout(fig, height=260, title="Verloop", hovermode="closest"))

    hours = a.hours_per_state_per_day(intervals)
    if len(hours) > 1:
        hours.columns = [c.fmt(v, reg) for v in hours.columns]
        fig = go.Figure()
        for name in hours.columns:
            fig.add_trace(
                go.Bar(x=c.day_labels(hours.index), y=hours[name], name=name, marker_color=STATE_COLORS.get(name))
            )
        fig.update_yaxes(title_text="uur", range=[0, 24])
        c.show(c.layout(fig, height=300, title="Uren per stand per dag", barmode="stack"))

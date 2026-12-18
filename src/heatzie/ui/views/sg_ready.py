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

# Blocking inputs: an SG Ready "blokkering" or another external contact shows up here, also on firmware that does
# not give the SG Ready mode itself.
BLOCKINGS = (
    (
        "external_blocking",
        "Pomp geblokkeerd",
        "Een externe ingang blokkeert de pomp, bijvoorbeeld SG Ready-blokkering.",
    ),
    ("aux_blocked", "Bijverwarming geblokkeerd", "De bijverwarming mag nu niet bijspringen."),
    (
        "aux_step_blocking",
        "Stapgestuurde bijverwarming geblokkeerd",
        "De trappen van de bijverwarming zijn geblokkeerd.",
    ),
)
BLOCK_COLOR = "#e03131"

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
    blockings = [role for role, _, _ in BLOCKINGS if data.has(role)]
    if not data.has("sg_ready_state"):
        st.info(
            "De SG Ready-stand is bij deze pomp niet als register gevonden. "
            "Of die leesbaar is, hangt af van de firmware; controleer de registerexport van de pomp."
            + (" Wel te zien: of de pomp of de bijverwarming geblokkeerd is, hieronder." if blockings else "")
        )
        if blockings:
            _, since, _, _ = c.period_picker("sg_period", ["24 uur", "7 dagen", "30 dagen"], "7 dagen")
            blocking(since)
        return
    _, since, _, _ = c.period_picker("sg_period", ["24 uur", "7 dagen", "30 dagen"], "7 dagen")
    live(since)
    if blockings:
        blocking(since)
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
    marks = data.marks(since)
    c.mark(fig, marks, start=start, end=end)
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
        c.mark(fig, marks, c.on_days(hours.index))
        c.show(c.layout(fig, height=300, title="Uren per stand per dag", barmode="stack"))


@st.fragment(run_every=c.refresh_s())
def blocking(since: int) -> None:
    """Whether the pump or its additional heater is blocked now, and when it was in the period."""
    data = c.Data.load()
    present = [(role, name, help_) for role, name, help_ in BLOCKINGS if data.has(role)]
    st.subheader("Blokkeringen")
    for col, (role, name, help_) in zip(st.columns(len(present)), present, strict=True):
        col.metric(name, "ja" if data.value(role) else "nee", help=help_)
    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    rows = []
    for role, name, _ in present:
        spans = a.where(a.intervals_from_changes(data.changes(role, since), start, end), lambda v: v > 0)
        rows += [{"start": s, "end": e, "Blokkering": name} for s, e in spans[["start", "end"]].itertuples(index=False)]
    if not rows:
        st.caption("Geen blokkeringen in deze periode.")
        return
    fig = px.timeline(pd.DataFrame(rows), x_start="start", x_end="end", y="Blokkering")
    fig.update_traces(marker_color=BLOCK_COLOR)
    fig.update_yaxes(title=None)
    fig.update_xaxes(range=[start, end])
    c.mark(fig, data.marks(since), start=start, end=end)
    c.show(c.layout(fig, height=60 + 50 * len(present), title="Wanneer geblokkeerd", hovermode="closest"))

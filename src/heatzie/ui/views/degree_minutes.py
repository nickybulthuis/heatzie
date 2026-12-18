"""Graadminuten: degree minutes against the start thresholds, with compressor and additional heat."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

DM_SETTINGS = ("dm_start_compressor", "dm_diff_start_aux", "heating_curve", "heating_offset")


def compressor_starts(df: pd.DataFrame) -> pd.Series:
    """The degree minutes at each compressor start: the first sample with Hz above 0 after one at 0."""
    if "compressor_hz" not in df or "degree_minutes" not in df:
        return pd.Series(dtype=float)
    on = df["compressor_hz"].dropna() > 0
    starts = on & ~on.shift(fill_value=True)  # the first sample is no start: what came before is unknown
    return df["degree_minutes"].reindex(starts[starts].index).dropna()


def observed_start(starts: pd.Series, last: int = 3) -> float | None:
    """Where the compressor started in practice: the median of the last few starts. For firmware that does not
    give the start setting as a register."""
    return float(starts.iloc[-last:].median()) if len(starts) >= 2 else None


def render() -> None:
    st.header("Graadminuten")
    intro(
        "Graadminuten zijn de teller waarmee een NIBE beslist wanneer de compressor en de bijverwarming starten. Hier "
        "zie je hoe diep ze wegzakken en hoe vaak de dure bijverwarming (ELK) daardoor bijspringt.",
        "Elke minuut telt de pomp het verschil tussen de werkelijke en de berekende aanvoer op: (aanvoer − berekende "
        "aanvoer) per minuut. Is het water kouder dan de stooklijn vraagt, dan zakken de graadminuten onder nul.\n\n"
        "- Zakken ze tot de **startwaarde van de compressor**, dan start de compressor.\n"
        "- Zakken ze nog verder, tot de startwaarde min het **verschil voor de bijverwarming**, dan springt de "
        "elektrische bijverwarming bij.\n"
        "- Draait de compressor en is het water warm genoeg, dan lopen de graadminuten weer op tot de stopwaarde.\n\n"
        "Beide drempels zijn instellingen van de pomp; HeatZIE tekent ze als horizontale lijn als de pomp ze "
        "doorgeeft.",
    )
    data = c.Data.load()
    if not data.has("degree_minutes"):
        st.info("Deze pomp levert geen graadminuten (geen register met rol degree_minutes gevonden).")
        return
    _, since, _, _ = c.period_picker("dm_period", ["6 uur", "24 uur", "7 dagen", "30 dagen"], "24 uur")
    live(since)


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    start = data.value("dm_start_compressor")
    diff = data.value("dm_diff_start_aux")
    aux_start = start - diff if start is not None and diff is not None else None

    df = data.series(["degree_minutes", "compressor_hz", "aux_heater"], since)
    dm = df.get("degree_minutes")
    starts = compressor_starts(df)
    observed = observed_start(starts) if start is None else None

    col = st.columns(4)
    col[0].metric("Nu", data.text("degree_minutes"), help=HELP["degree_minutes"])
    col[1].metric("Laagste in periode", "–" if dm is None or dm.dropna().empty else f"{dm.min():.0f} DM")
    if start is not None and dm is not None:
        col[2].metric(
            "Uren onder start compressor",
            f"{a.time_below(dm, start, c.max_gap_s()):.1f}".replace(".", ","),
            help=f"Tijd met graadminuten ≤ {start:.0f}, de startwaarde van de compressor: de pomp had warmte nodig.",
        )
    elif not starts.empty:
        col[2].metric(
            "Bij laatste compressorstart",
            f"{starts.iloc[-1]:.0f} DM",
            help="De graadminuten op het moment dat de compressor voor het laatst startte. De startwaarde zelf is bij "
            "deze firmware niet als register leesbaar; zo zie je waar de pomp in de praktijk aanslaat.",
        )
    if aux_start is not None and dm is not None:
        col[3].metric(
            "Uren onder start bijverwarming",
            f"{a.time_below(dm, aux_start, c.max_gap_s()):.1f}".replace(".", ","),
            help=f"Tijd met graadminuten ≤ {aux_start:.0f}: vanaf hier mag de elektrische bijverwarming bijspringen.",
        )

    if df.empty or dm is None:
        st.info("Nog geen gegevens in deze periode.")
        return
    df = a.thin(df)
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.7, 0.3],
        vertical_spacing=0.04,
        specs=[[{}], [{"secondary_y": True}]],
    )
    fig.add_trace(
        go.Scatter(x=df.index, y=df["degree_minutes"], name="Graadminuten", line=dict(color=c.COLORS["dm"], width=2)),
        1,
        1,
    )
    c.hline(fig, 0, "0", row=1, col=1)
    c.hline(fig, start, f"start compressor ({start:.0f})" if start is not None else "", c.COLORS["hz"], row=1, col=1)
    if observed is not None:
        c.hline(fig, observed, f"waargenomen start compressor (≈ {observed:.0f})", c.COLORS["hz"], row=1, col=1)
    if not starts.empty:
        fig.add_trace(
            go.Scatter(
                x=starts.index,
                y=starts,
                mode="markers",
                name="Compressorstart",
                marker=dict(symbol="triangle-up", size=10, color=c.COLORS["hz"], line=dict(width=1, color="#fff")),
            ),
            1,
            1,
        )
    c.hline(
        fig,
        aux_start,
        f"start bijverwarming ({aux_start:.0f})" if aux_start is not None else "",
        c.COLORS["aux"],
        row=1,
        col=1,
    )
    if "compressor_hz" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["compressor_hz"],
                name="Compressor (Hz)",
                fill="tozeroy",
                line=dict(color=c.COLORS["hz"], shape="hv"),
            ),
            2,
            1,
        )
    if "aux_heater" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["aux_heater"],
                name="Bijverwarming (trappen)",
                line=dict(color=c.COLORS["aux"], shape="hv"),
            ),
            2,
            1,
            secondary_y=True,
        )
        fig.update_yaxes(
            title_text="trappen", row=2, col=1, secondary_y=True, rangemode="tozero", showgrid=False, dtick=1
        )
    fig.update_yaxes(title_text="DM", row=1, col=1)
    fig.update_yaxes(title_text="Hz", row=2, col=1, rangemode="tozero")
    c.mark(fig, data.marks(since, DM_SETTINGS))
    c.show(c.layout(fig, height=520))
    st.caption(
        "Boven: de graadminuten met de drempels als lijn. Onder: compressor (Hz) en bijverwarming (trappen). Zie je de "
        "paarse lijn onder de rode drempel zakken, dan mocht de bijverwarming aan. De driehoekjes zijn de momenten "
        "waarop de compressor startte."
        + (
            " Deze firmware geeft de startwaarde van de compressor niet als register; de lijn 'waargenomen start' is "
            "de mediaan van de laatste drie starts."
            if observed is not None
            else ""
        )
    )
    spread(dm, start, aux_start, data.marks(since, DM_SETTINGS))
    c.missing_note(data, "dm_start_compressor", "dm_diff_start_aux", "compressor_hz", "aux_heater")


def spread(dm: pd.Series, start: float | None, aux_start: float | None, marks: pd.DataFrame) -> None:
    """How deep the degree minutes went: per day the hours past each threshold, and how the values spread."""
    dm = dm.dropna()
    if dm.empty or dm.index[-1] - dm.index[0] < pd.Timedelta(days=2):
        return
    left, right = st.columns(2)
    gap = c.max_gap_s()
    with left:
        fig = go.Figure()
        days = pd.DatetimeIndex([])
        for threshold, name, color in (
            (start, "onder start compressor", c.COLORS["hz"]),
            (aux_start, "onder start bijverwarming", c.COLORS["aux"]),
        ):
            if threshold is not None:
                hours = a.hours_below_per_day(dm, threshold, gap)
                fig.add_trace(go.Bar(x=c.day_labels(hours.index), y=hours, name=name, marker_color=color))
                days = days.union(hours.index)
        fig.update_yaxes(title_text="uur", rangemode="tozero")
        c.mark(fig, marks, c.on_days(days))
        c.show(c.layout(fig, height=300, title="Uren onder de drempels per dag"))
    with right:
        fig = go.Figure(go.Histogram(x=dm, nbinsx=40, marker_color=c.COLORS["dm"], name="graadminuten"))
        for threshold, color in ((start, c.COLORS["hz"]), (aux_start, c.COLORS["aux"])):
            if threshold is not None:
                fig.add_vline(x=threshold, line=dict(color=color, dash="dot"))
        fig.update_xaxes(title_text="DM")
        fig.update_yaxes(title_text="metingen")
        c.show(c.layout(fig, height=300, title="Verdeling van de graadminuten", hovermode="closest", showlegend=False))
    st.caption(
        "Veel uren onder de start van de bijverwarming betekent dat het ELK vaak bijspringt: dat kost veel stroom. "
        "Oorzaken: een te steile stooklijn na een koude nacht, ontdooien, of een te kleine afstand tussen de start van "
        "compressor en bijverwarming. Vergelijk na een wijziging op de pagina Wijzigingen."
    )

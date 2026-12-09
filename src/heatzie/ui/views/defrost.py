"""Ontdooien: how often and how long the outdoor unit defrosts, against outdoor temperature.

With a defrost register (role ``defrosting``) every defrost is exact: the
collector logs each change. Without one, defrosts are estimated from the
supply dropping below the return while the compressor runs, and labelled so.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.ui import common as c


def render() -> None:
    st.header("Ontdooien")
    st.caption(
        "Rond het vriespunt bevriest de verdamper van het buitendeel. De pomp ontdooit dan een paar minuten door de "
        "kringloop om te keren: warmte uit het verwarmingswater gaat naar buiten. Veel ontdooiingen kosten energie."
    )
    data = c.Data.load()
    exact = data.has("defrosting")
    if not exact and not data.has("supply_temp", "return_temp", "compressor_hz"):
        st.info("Deze pomp levert geen ontdooistatus, en ook niet genoeg gegevens om ontdooiingen te schatten.")
        c.missing_note(data, "defrosting", "supply_temp", "return_temp", "compressor_hz")
        return
    if not exact:
        st.warning(
            "Geen ontdooiregister gevonden: ontdooiingen zijn **geschat** uit een aanvoer die onder de retour "
            "zakt terwijl de compressor draait."
        )
    _, since, _, _ = c.period_picker("defrost_period", ["24 uur", "7 dagen", "30 dagen"], "7 dagen")
    live(since, exact)


def defrost_spans(data: c.Data, since: int, exact: bool) -> pd.DataFrame:
    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    if exact:
        iv = a.intervals_from_changes(data.changes("defrosting", since), start, end)
        return a.where(iv, lambda v: v >= 1)
    df = data.series(["supply_temp", "return_temp", "compressor_hz"], since)
    return a.estimate_defrosts(df, c.max_gap_s())


@st.fragment(run_every=c.refresh_s())
def live(since: int, exact: bool) -> None:
    data = c.Data.load()
    spans = defrost_spans(data, since, exact)
    minutes = a.span_minutes(spans)
    today = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    today_minutes = minutes[minutes.index >= today] if not minutes.empty else minutes

    col = st.columns(4)
    if exact:
        col[0].metric(data.label("defrosting", "Nu aan het ontdooien"), data.text("defrosting"))
    word = "geschat" if not exact else None
    col[1].metric("Vandaag", f"{len(today_minutes)}×", delta=word, delta_color="off", delta_arrow="off")
    col[2].metric(
        "Gemiddelde duur",
        "–" if minutes.empty else f"{minutes.mean():.1f} min".replace(".", ","),
        help="Over de gekozen periode",
    )
    if data.has("time_to_defrost"):
        col[3].metric(
            "Tijd tot ontdooien",
            data.text("time_to_defrost"),
            help="Volgens de pomp; loopt alleen af terwijl de compressor draait",
        )

    if spans.empty:
        st.info("Geen ontdooiingen in deze periode.")
    else:
        per_day(data, spans, minutes, since)
        events(minutes)
    detail(data, spans)
    c.missing_note(data, "defrosting", "time_to_defrost", "outdoor_temp")


def per_day(data: c.Data, spans: pd.DataFrame, minutes: pd.Series, since: int) -> None:
    days = pd.DataFrame(
        {
            "Aantal": minutes.groupby(minutes.index.normalize()).size(),
            "Minuten": minutes.groupby(minutes.index.normalize()).sum(),
        }
    )
    outdoor = data.series(["outdoor_temp"], since)
    if "outdoor_temp" in outdoor:
        days["Buiten"] = a.daily_mean(outdoor["outdoor_temp"])
    days = days.dropna(subset=["Aantal"]).fillna({"Minuten": 0})
    if len(days) < 2:
        return
    labels = c.day_labels(days.index)
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            x=labels,
            y=days["Aantal"],
            name="Ontdooiingen",
            marker_color=c.COLORS["defrost"],
            customdata=days["Minuten"],
            hovertemplate="%{y} keer, %{customdata:.0f} min<extra></extra>",
        )
    )
    if "Buiten" in days:
        fig.add_trace(
            go.Scatter(
                x=labels,
                y=days["Buiten"],
                name=data.label("outdoor_temp", "Gem. buiten (°C)"),
                mode="lines+markers",
                line=dict(color=c.COLORS["outdoor"]),
            ),
            secondary_y=True,
        )
        fig.update_yaxes(title_text="°C", secondary_y=True, showgrid=False, tickformat=".0f")
    fig.update_yaxes(title_text="aantal", secondary_y=False, rangemode="tozero")
    c.show(c.layout(fig, height=320, title="Ontdooiingen per dag"))

    complete = days.iloc[:-1].dropna(subset=["Buiten"]) if "Buiten" in days else pd.DataFrame()
    if len(complete) >= 3:
        fig = go.Figure(
            go.Scatter(
                x=complete["Buiten"],
                y=complete["Aantal"],
                mode="markers",
                text=c.day_labels(complete.index),
                marker=dict(size=10, color=c.COLORS["defrost"]),
                hovertemplate="%{text}: %{x:.1f} °C, %{y} keer<extra></extra>",
            )
        )
        fig.update_xaxes(title_text="gemiddelde buitentemperatuur (°C)")
        fig.update_yaxes(title_text="ontdooiingen per dag", rangemode="tozero")
        c.show(c.layout(fig, height=320, title="Ontdooiingen tegen buitentemperatuur", hovermode="closest"))


def events(minutes: pd.Series) -> None:
    with st.expander(f"Alle {len(minutes)} ontdooiingen in deze periode"):
        fig = go.Figure(
            go.Scatter(
                x=minutes.index,
                y=minutes,
                mode="markers",
                marker=dict(color=c.COLORS["defrost"], size=6),
                hovertemplate="%{x|%d-%m %H:%M}: %{y:.1f} min<extra></extra>",
            )
        )
        fig.update_yaxes(title_text="duur (min)", rangemode="tozero")
        c.show(c.layout(fig, height=260, hovermode="closest"))


def detail(data: c.Data, spans: pd.DataFrame) -> None:
    since = int(time.time() - 24 * 3600)
    df = data.series(["supply_temp", "return_temp", "outdoor_temp"], since)
    if df.empty:
        return
    fig = go.Figure()
    for role, name, color in (
        ("supply_temp", "Aanvoer", c.COLORS["supply"]),
        ("return_temp", "Retour", c.COLORS["return"]),
    ):
        if role in df:
            fig.add_trace(go.Scatter(x=df.index, y=df[role], name=data.label(role, name), line=dict(color=color)))
    recent = spans[spans["end"] >= df.index[0]] if not spans.empty else spans
    c.shade(fig, recent, c.COLORS["defrost"], "ontdooien", opacity=0.25)
    fig.update_yaxes(title_text="°C")
    c.show(c.layout(fig, height=340, title="Laatste 24 uur: aanvoer en retour"))

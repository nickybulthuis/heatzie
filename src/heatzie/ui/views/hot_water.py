"""Boiler: hot water temperature against start/stop, charges per day and additional heat used for it."""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie.ui import common as c

PRIO_HOT_WATER = 20  # NIBE priority value for hot water
MODE_SUFFIX = {0: "low", 1: "normal", 2: "high"}  # hot water mode -> start/stop role suffix


def render() -> None:
    st.header("Boiler")
    data = c.Data.load()
    if not data.has("dhw_top") and not data.has("dhw_charge"):
        st.info("Deze pomp levert geen boilertemperatuur.")
        return
    _, since, _, _ = c.period_picker("dhw_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    live(since)


def thresholds(data: c.Data) -> tuple[float | None, float | None, str]:
    mode = data.value("dhw_mode")
    suffix = MODE_SUFFIX.get(int(mode), "normal") if mode is not None else "normal"
    return data.value(f"dhw_start_{suffix}"), data.value(f"dhw_stop_{suffix}"), data.text("dhw_mode")


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    now = time.time()
    start_ts = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end_ts = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(c.tz())
    start_t, stop_t, mode_text = thresholds(data)

    hw_spans = aux_hw = pd.DataFrame(columns=["start", "end"])
    if data.has("priority"):
        prio = a.intervals_from_changes(data.changes("priority", since), start_ts, end_ts)
        hw_spans = a.where(prio, lambda v: v == PRIO_HOT_WATER)
        if data.has("aux_heater"):
            aux = a.intervals_from_changes(data.changes("aux_heater", since), start_ts, end_ts)
            aux_hw = a.intersect(hw_spans, a.where(aux, lambda v: v > 0))

    today = end_ts.normalize()
    charges_today = int(((hw_spans["start"] >= today) if not hw_spans.empty else pd.Series(dtype=bool)).sum())
    aux_today = a.hours_per_day(aux_hw)
    aux_today_min = float(aux_today.get(today, 0.0)) * 60

    col = st.columns(4)
    col[0].metric(data.label("dhw_top", "Boiler boven"), data.text("dhw_top"))
    col[1].metric(data.label("dhw_charge", "Laadtemperatuur"), data.text("dhw_charge"))
    col[2].metric(
        "Stand",
        mode_text,
        help=None if start_t is None else f"Start {start_t:.1f} °C, stop {stop_t:.1f} °C".replace(".", ","),
    )
    if data.has("priority"):
        col[3].metric(
            "Ladingen vandaag",
            charges_today,
            delta=f"ELK {aux_today_min:.0f} min" if data.has("aux_heater") else None,
            delta_color="off",
            delta_arrow="off",
        )

    df = data.series(["dhw_top", "dhw_charge"], since)
    if df.empty:
        st.info("Nog geen gegevens in deze periode.")
        return
    df = a.thin(df)
    fig = go.Figure()
    if "dhw_top" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["dhw_top"],
                name=data.label("dhw_top", "Boiler boven"),
                line=dict(color=c.COLORS["dhw"], width=2),
            )
        )
    if "dhw_charge" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["dhw_charge"],
                name=data.label("dhw_charge", "Laadtemperatuur"),
                line=dict(color=c.COLORS["dhw2"]),
            )
        )
    c.hline(fig, start_t, f"start ({mode_text})", c.COLORS["return"])
    c.hline(fig, stop_t, f"stop ({mode_text})", c.COLORS["supply"])
    c.shade(fig, hw_spans.tail(200), c.COLORS["dhw"], "warm water")
    c.shade(fig, aux_hw.tail(200), c.COLORS["aux"], "ELK tijdens warm water", opacity=0.35)
    fig.update_yaxes(title_text="°C")
    c.show(c.layout(fig, height=420))

    if data.has("priority") and not hw_spans.empty:
        per_day = pd.DataFrame(
            {
                "Ladingen": hw_spans.groupby(hw_spans["start"].dt.normalize()).size(),
                "ELK (min)": a.hours_per_day(aux_hw) * 60,
            }
        ).fillna(0)
        if len(per_day) > 1:
            days = c.day_labels(per_day.index)
            left, right = st.columns(2)
            with left:
                fig = go.Figure(go.Bar(x=days, y=per_day["Ladingen"], marker_color=c.COLORS["dhw"]))
                fig.update_yaxes(title_text="ladingen", dtick=1)
                c.show(c.layout(fig, height=280, title="Ladingen per dag"))
            if data.has("aux_heater"):
                with right:
                    fig = go.Figure(go.Bar(x=days, y=per_day["ELK (min)"], marker_color=c.COLORS["aux"]))
                    fig.update_yaxes(title_text="minuten", rangemode="tozero")
                    c.show(c.layout(fig, height=280, title="ELK tijdens warm water per dag"))
    c.missing_note(data, "dhw_top", "dhw_charge", "dhw_mode", "priority", "aux_heater")

"""Ontdooien: how often and how long the outdoor unit defrosts, against outdoor temperature.

With a defrost register (role ``defrosting``) every defrost is exact: the
collector logs each change. Without one, defrosts are estimated from the
supply dropping below the return while the compressor runs, and labelled so.

With an additional-heat register (role ``aux_heater``) the page also shows
how often the ELK was on during a defrost or in the recovery after it.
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

AFTER_MIN = 15  # minutes after a defrost that still count as its recovery


def render() -> None:
    st.header("Ontdooien")
    intro(
        "Een luchtwarmtepomp moet bij koud, vochtig weer af en toe zijn buitendeel ontdooien. Hier zie je hoe vaak en "
        "hoe lang dat gebeurt, en of de bijverwarming daardoor bijspringt.",
        HELP["defrost"]
        + "\n\nDe meeste ontdooiingen vallen bij vochtig weer rond het vriespunt: dan zit er het meeste water in de "
        "lucht dat op de verdamper kan bevriezen. Bij strenge, droge vorst is het vaak minder.",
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
    # Stored by the collector, so estimates older than the raw samples stay exact too.
    return data.events(ev.DEFROST_ESTIMATE, since)[["start", "end"]]


def aux_spans(data: c.Data, since: int) -> pd.DataFrame:
    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    return a.where(a.intervals_from_changes(data.changes("aux_heater", since), start, end), lambda v: v > 0)


@st.fragment(run_every=c.refresh_s())
def live(since: int, exact: bool) -> None:
    data = c.Data.load()
    spans = defrost_spans(data, since, exact)
    minutes = a.span_minutes(spans)
    today = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    today_minutes = minutes[minutes.index >= today] if not minutes.empty else minutes

    aux = aux_spans(data, since) if data.has("aux_heater") else None
    around = a.aux_around_defrosts(spans, aux, AFTER_MIN) if aux is not None else None
    with_elk: pd.Series | None = None
    if around is not None:
        with_elk = around["aux_during"] + around["aux_after"] > 0

    col = st.columns(5)
    if exact:
        col[0].metric(data.label("defrosting", "Nu aan het ontdooien"), data.text("defrosting"), help=HELP["defrost"])
    word = "geschat" if not exact else None
    col[1].metric(
        "Vandaag",
        f"{len(today_minutes)}×",
        delta=word,
        delta_color="off",
        delta_arrow="off",
        help="Aantal ontdooiingen sinds middernacht.",
    )
    col[2].metric(
        "Gemiddelde duur",
        "–" if minutes.empty else f"{minutes.mean():.1f} min".replace(".", ","),
        help="Gemiddelde duur van een ontdooiing over de gekozen periode.",
    )
    if around is not None and with_elk is not None:
        elk_minutes = float(around["aux_during"].sum() + around["aux_after"].sum())
        col[3].metric(
            "Met bijverwarming",
            f"{int(with_elk.sum())} van {len(around)}",
            delta=f"{c.nl(elk_minutes, 0)} min ELK",
            delta_color="off",
            delta_arrow="off",
            help=f"Ontdooiingen in de gekozen periode waarbij de ELK aan stond, tijdens de ontdooiing of in de "
            f"{AFTER_MIN} minuten erna, met de ELK-minuten in die tijd",
        )
    if data.has("time_to_defrost"):
        col[4].metric(
            "Tijd tot ontdooien",
            data.text("time_to_defrost"),
            help="Volgens de pomp: hoe lang de compressor nog draait tot de volgende ontdooiing. Loopt alleen af "
            "terwijl de compressor draait.",
        )

    if spans.empty:
        st.info("Geen ontdooiingen in deze periode.")
    else:
        per_day(data, minutes, since, with_elk)
        events(minutes, with_elk, data.marks(since))
    if with_elk is not None and with_elk.any():
        st.caption(
            f"Rood: de bijverwarming (ELK) stond aan tijdens de ontdooiing of in de {AFTER_MIN} minuten erna. "
            "Ontdooien kost warmte uit het verwarmingswater en dus graadminuten; stonden die al laag, dan haalt "
            "de ontdooiing ze onder de startdrempel van de bijverwarming. Stond de ELK al aan vóór de ontdooiing, "
            "dan is die niet de oorzaak. Zie ook Graadminuten."
        )
    detail(data, spans, aux)
    c.missing_note(data, "defrosting", "time_to_defrost", "aux_heater", "outdoor_temp")


def per_day(data: c.Data, minutes: pd.Series, since: int, with_elk: pd.Series | None) -> None:
    day = minutes.index.normalize()
    days = pd.DataFrame(
        {
            "Aantal": minutes.groupby(day).size(),
            "Minuten": minutes.groupby(day).sum(),
            # with_elk has one entry per defrost, in the same order as minutes.
            "Met ELK": pd.Series(with_elk.to_numpy(dtype=int), index=minutes.index).groupby(day).sum()
            if with_elk is not None
            else 0,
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
    elk = with_elk is not None
    fig.add_trace(
        go.Bar(
            x=labels,
            y=days["Aantal"] - days["Met ELK"],
            name="Ontdooiingen zonder ELK" if elk else "Ontdooiingen",
            marker_color=c.COLORS["defrost"],
            customdata=days[["Aantal", "Minuten"]],
            hovertemplate="%{customdata[0]} keer, %{customdata[1]:.0f} min<extra></extra>",
        )
    )
    if elk:
        fig.add_trace(
            go.Bar(
                x=labels,
                y=days["Met ELK"],
                name="waarvan met ELK",
                marker_color=c.COLORS["aux"],
                hovertemplate="%{y} met ELK<extra></extra>",
            )
        )
        fig.update_layout(barmode="stack", legend_traceorder="normal")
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
    c.mark(fig, data.marks(since), c.on_days(days.index, labels))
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


def events(minutes: pd.Series, with_elk: pd.Series | None, marks: pd.DataFrame) -> None:
    with st.expander(f"Alle {len(minutes)} ontdooiingen in deze periode"):
        elk = with_elk.to_numpy() if with_elk is not None else [False] * len(minutes)
        fig = go.Figure(
            go.Scatter(
                x=minutes.index,
                y=minutes,
                mode="markers",
                marker=dict(color=[c.COLORS["aux"] if e else c.COLORS["defrost"] for e in elk], size=6),
                customdata=["met ELK" if e else "" for e in elk],
                hovertemplate="%{x|%d-%m %H:%M}: %{y:.1f} min %{customdata}<extra></extra>",
            )
        )
        fig.update_yaxes(title_text="duur (min)", rangemode="tozero")
        c.mark(fig, marks)
        c.show(c.layout(fig, height=260, hovermode="closest"))


def detail(data: c.Data, spans: pd.DataFrame, aux: pd.DataFrame | None) -> None:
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
    if aux is not None and not aux.empty:
        c.shade(fig, aux[aux["end"] >= df.index[0]], c.COLORS["aux"], "bijverwarming (ELK)", opacity=0.15)
    fig.update_yaxes(title_text="°C")
    c.mark(fig, data.marks(since))
    c.show(c.layout(fig, height=340, title="Laatste 24 uur: aanvoer en retour"))
    st.caption(
        "Tijdens een ontdooiing (blauw vlak) zakt de aanvoer, soms onder de retour: de pomp haalt dan warmte uit het "
        "verwarmingswater."
    )

"""Compressor: how long each run lasts and how often it starts (short cycling).

A run is a stretch with the compressor frequency above 0. Many short runs
(pendelen) wear the compressor and cost efficiency; they happen most when the
heat demand is below what the pump can deliver at its lowest frequency.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie import events as ev
from heatzie.refrigerant import saturation_temp
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

# Refrigerant circuit sensors, hot side first.
PRESSURES = (
    ("condenser_pressure", "Hogedruk", "#c92a2a"),
    ("low_pressure", "Lagedruk", "#1864ab"),
)
REFRIGERANT = (
    ("discharge_temp", "Persgas", "#c92a2a"),
    ("condenser_temp", "Condensor", "#e8590c"),
    ("liquid_line_temp", "Vloeistofleiding", "#f08c00"),
    ("suction_gas_temp", "Zuiggas", "#1c7ed6"),
    ("evaporator_temp", "Verdamper", "#1864ab"),
)

SHORT_RUN_MIN = 10  # runs shorter than this count as short cycling
LIMIT_HZ = 5  # actual this far below requested counts as limited


def render() -> None:
    st.header("Compressor")
    intro(
        "De compressor is het hart van de warmtepomp. Hier zie je hoe vaak hij start en hoe lang hij draait: weinig, "
        "lange runs zijn goed; veel korte runs (pendelen) slijten de compressor en kosten rendement.",
        HELP["compressor_run"] + f" Runs korter dan {SHORT_RUN_MIN} minuten tellen hier als kort.\n\n"
        "Pendelen gebeurt vooral als het huis minder warmte vraagt dan de pomp op zijn laagste toerental levert, "
        "meestal bij zacht weer. " + HELP["compressor_hz"],
    )
    data = c.Data.load()
    if not data.has("compressor_hz"):
        st.info("Deze pomp levert geen compressorfrequentie (rol compressor_hz).")
        return
    _, since, _, _ = c.period_picker("compressor_period", ["24 uur", "7 dagen", "30 dagen", "1 jaar"], "7 dagen")
    live(since)


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    runs = with_cycle_columns(data.events(ev.COMPRESSOR_RUN, since))
    today = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    summary(runs, today)
    lifetime(data)
    if runs.empty:
        st.info("Nog geen compressorruns in deze periode.")
    else:
        per_day(runs, data.marks(since))
        by_outdoor(runs)
        length_histogram(runs)
    requested_vs_actual(data, since)
    refrigerant(data, since)
    c.missing_note(data, "compressor_hz", "compressor_hz_requested", "priority", "outdoor_temp", "electric_power")


def lifetime(data: c.Data) -> None:
    """The pump's own counters since installation, and when the compressor starts again while it is off."""
    hours, starts = data.value("compressor_hours"), data.value("compressor_starts")
    hz, wait = data.value("compressor_hz"), data.value("compressor_time_to_start")
    tiles = []
    if hours is not None:
        tiles.append(
            (
                "Draaiuren totaal",
                f"{c.nl(hours, 0)} uur",
                "Uren dat de compressor gedraaid heeft sinds de installatie, volgens de teller van de pomp.",
            )
        )
    if hours is not None and starts:
        tiles.append(
            (
                "Draaiuren per start",
                f"{c.nl(hours / starts, 1)} uur",
                "Draaiuren gedeeld door het aantal "
                "starts sinds de installatie. Hoe hoger, hoe rustiger de compressor draait; onder een half uur "
                "pendelt hij veel.",
            )
        )
    if starts is not None:
        tiles.append(("Starts totaal", c.nl(starts, 0), "Hoe vaak de compressor gestart is sinds de installatie."))
    if hz == 0 and wait:
        tiles.append(
            (
                "Compressor start over",
                f"{c.nl(wait, 0)} min",
                "De compressor staat stil en wacht nog zo "
                "lang voor hij weer mag starten (beveiliging tegen te vaak starten).",
            )
        )
    if not tiles:
        return
    for col, (label, value, help_) in zip(st.columns(4), tiles, strict=False):
        col.metric(label, value, help=help_)


def with_cycle_columns(runs: pd.DataFrame) -> pd.DataFrame:
    """Add the pause before each run and whether it was short; label each run heating or hot water."""
    runs = runs.copy()
    runs["off_before"] = (runs["start"] - runs["end"].shift()).dt.total_seconds() / 60
    runs["short"] = runs["minutes"] < SHORT_RUN_MIN
    runs["purpose"] = runs["dhw"].map(lambda d: "warm water" if d >= 0.5 else ("verwarming" if d >= 0 else "onbekend"))
    return runs


def summary(runs: pd.DataFrame, today: pd.Timestamp) -> None:
    col = st.columns(4)
    todays = runs[runs["start"] >= today] if not runs.empty else runs
    col[0].metric(
        "Starts vandaag", len(todays), help="Hoe vaak de compressor vandaag is gestart, voor verwarmen en warm water."
    )
    if runs.empty:
        return
    col[1].metric(
        "Mediaan run",
        f"{c.nl(runs['minutes'].median(), 0)} min",
        help="De middelste runduur over de gekozen periode: de helft van de runs was korter, de helft langer.",
    )
    share = runs["short"].mean() * 100
    col[2].metric(
        f"Korter dan {SHORT_RUN_MIN} min",
        f"{share:.0f}%",
        delta=f"{int(runs['short'].sum())} van {len(runs)}",
        delta_color="off",
        delta_arrow="off",
        help="Aandeel korte runs in de gekozen periode. Veel korte runs heet pendelen.",
    )
    pauses = runs["off_before"].dropna()
    col[3].metric(
        "Mediaan pauze",
        "–" if pauses.empty else f"{c.nl(pauses.median(), 0)} min",
        help="Tijd tussen het einde van een run en de start van de volgende",
    )


def per_day(runs: pd.DataFrame, marks: pd.DataFrame) -> None:
    day = runs["start"].dt.normalize()
    days = pd.DataFrame(
        {
            "Kort": runs["short"].groupby(day).sum(),
            "Normaal": (~runs["short"]).groupby(day).sum(),
            "Uren": runs["minutes"].groupby(day).sum() / 60,
            "Buiten": runs["outdoor"].groupby(day).mean(),
        }
    )
    if len(days) < 2:
        return
    labels = c.day_labels(days.index)
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Bar(x=labels, y=days["Normaal"], name="Runs", marker_color=c.COLORS["hz"]))
    fig.add_trace(go.Bar(x=labels, y=days["Kort"], name=f"Runs < {SHORT_RUN_MIN} min", marker_color=c.COLORS["aux"]))
    if days["Buiten"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=labels,
                y=days["Buiten"],
                name="Gem. buiten tijdens runs (°C)",
                mode="lines+markers",
                line=dict(color=c.COLORS["outdoor"]),
            ),
            secondary_y=True,
        )
        fig.update_yaxes(title_text="°C", secondary_y=True, showgrid=False, tickformat=".0f")
    fig.update_yaxes(title_text="runs", secondary_y=False, rangemode="tozero")
    c.mark(fig, marks, c.on_days(days.index, labels))
    c.show(c.layout(fig, height=320, title="Runs per dag", barmode="stack"))
    st.caption("Aantal runs per dag, de korte in rood, met de gemiddelde buitentemperatuur.")


def by_outdoor(runs: pd.DataFrame) -> None:
    """Each run: length against outdoor temperature. Short runs in mild weather point at too much output."""
    points = runs.dropna(subset=["outdoor"])
    if points.empty:
        return
    fig = go.Figure()
    for purpose, color in (("verwarming", c.COLORS["hz"]), ("warm water", c.COLORS["dhw"]), ("onbekend", "#868e96")):
        sel = points[points["purpose"] == purpose]
        if sel.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sel["outdoor"],
                y=sel["minutes"],
                mode="markers",
                name=purpose,
                marker=dict(color=color, size=7, opacity=0.7),
                customdata=sel["start"].dt.strftime("%d-%m %H:%M"),
                hovertemplate="%{customdata}: %{y:.0f} min bij %{x:.1f} °C<extra></extra>",
            )
        )
    # A trace, not c.hline: annotations on a log axis take the exponent, which would blow up the axis.
    fig.add_trace(
        go.Scatter(
            x=[points["outdoor"].min(), points["outdoor"].max()],
            y=[SHORT_RUN_MIN, SHORT_RUN_MIN],
            mode="lines",
            name=f"grens kort ({SHORT_RUN_MIN} min)",
            line=dict(color=c.COLORS["aux"], dash="dot", width=1),
            hoverinfo="skip",
        )
    )
    fig.update_xaxes(title_text="gemiddelde buitentemperatuur tijdens de run (°C)")
    ticks = {1: "1 min", 5: "5 min", 10: "10 min", 30: "30 min", 60: "1 uur", 240: "4 uur", 1440: "1 dag"}
    ticks.update({1440 * d: f"{d} dagen" for d in (2, 4, 8)})
    fig.update_yaxes(title_text="duur", type="log", tickvals=list(ticks), ticktext=list(ticks.values()))
    c.show(c.layout(fig, height=360, title="Runduur tegen buitentemperatuur", hovermode="closest"))
    st.caption("Elke stip is een run. Veel stippen onder de rode lijn bij zacht weer: de pomp pendelt.")


LENGTH_EDGES = [0, 5, 10, 20, 30, 60, 120, 240, 480, 1440, float("inf")]
LENGTH_NAMES = ["< 5", "5–10", "10–20", "20–30", "30–60", "1–2 uur", "2–4 uur", "4–8 uur", "8–24 uur", "> 1 dag"]
PURPOSES = (("verwarming", "hz"), ("warm water", "dhw"), ("onbekend", None))


def length_bins(runs: pd.DataFrame) -> pd.DataFrame:
    """Runs and their running time per duration class and purpose: columns class, purpose, runs, hours."""
    df = pd.DataFrame(
        {
            "class": pd.cut(runs["minutes"], LENGTH_EDGES, labels=LENGTH_NAMES, right=False),
            "purpose": pd.Categorical(runs["purpose"], [p for p, _ in PURPOSES if (runs["purpose"] == p).any()]),
            "minutes": runs["minutes"],
        }
    )
    out = df.groupby(["purpose", "class"], observed=False)["minutes"].agg(runs="count", hours="sum").reset_index()
    return out.assign(
        hours=out["hours"] / 60, purpose=out["purpose"].astype(str), **{"class": out["class"].astype(str)}
    )


def _duration(hours: float) -> str:
    return "" if hours <= 0 else f"{c.nl(hours * 60, 0)} min" if hours < 1 else f"{c.nl(hours, 1)} uur"


def length_histogram(runs: pd.DataFrame) -> None:
    bins = length_bins(runs)
    fig = go.Figure()
    for purpose, key in PURPOSES:
        sel = bins[bins["purpose"] == purpose]
        if sel.empty:
            continue
        fig.add_trace(
            go.Bar(
                x=sel["class"],
                y=sel["runs"],
                name=purpose,
                marker_color=c.COLORS[key] if key else "#868e96",
                # The running time on the bar: one run of a day says more than "1".
                text=[_duration(h) for h in sel["hours"]],
                textposition="inside",
                customdata=sel["hours"],
                hovertemplate="%{y} runs, samen %{customdata:.1f} uur<extra>%{fullData.name}</extra>",
            )
        )
    most = int(bins.groupby("class", observed=False)["runs"].sum().max()) if not bins.empty else 0
    fig.update_xaxes(title_text="duur van de run")
    # Whole runs only: no 0.2 run on the axis.
    fig.update_yaxes(title_text="runs", rangemode="tozero", tickformat="d", dtick=max(1, -(-most // 5)))
    c.show(c.layout(fig, height=300, title="Verdeling van de runduur", barmode="stack"))
    st.caption(
        "In elke staaf staat hoe lang de compressor in die runs samen draaide. Warmwaterladingen zijn vanzelf "
        "langere runs. Veel korte verwarmingsruns bij zacht weer betekenen dat de pomp op zijn laagste frequentie "
        "nog te veel levert; een hogere startdrempel voor graadminuten of een lagere "
        "stooklijn kan dan helpen."
    )


def requested_vs_actual(data: c.Data, since: int) -> None:
    """The frequency the controller asks for against what the compressor runs at.

    A lasting gap means something limits the compressor: the start-up ramp, a
    power or current limit, SG Ready blocking, or protection of the outdoor unit."""
    if not data.has("compressor_hz_requested"):
        return
    since = max(since, int(time.time() - 7 * 86400))  # a detail chart: at most a week
    df = data.series(["compressor_hz", "compressor_hz_requested"], since)
    if df.empty or "compressor_hz" not in df:
        return
    st.subheader("Gevraagd tegenover werkelijk")
    st.caption("Het toerental dat de regelaar vraagt, tegen wat de compressor werkelijk draait.")
    gap = df["compressor_hz_requested"] - df["compressor_hz"]
    steps = a.step_durations(df.index, c.max_gap_s())
    asked = df["compressor_hz_requested"] > 0
    limited = asked & (gap > LIMIT_HZ)
    col = st.columns(3)
    col[0].metric(data.label("compressor_hz_requested", "Gevraagd"), data.text("compressor_hz_requested"))
    col[1].metric(data.label("compressor_hz", "Werkelijk"), data.text("compressor_hz"))
    asked_h = float(steps[asked].sum() / a.HOUR)
    col[2].metric(
        f"Meer dan {LIMIT_HZ} Hz onder gevraagd",
        "–" if asked_h == 0 else f"{steps[limited].sum() / a.HOUR / asked_h * 100:.0f}%",
        help="Aandeel van de tijd dat er om de compressor gevraagd werd, in de getoonde periode (hoogstens 7 dagen)",
    )
    df = a.thin(df)
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["compressor_hz_requested"],
            name=data.label("compressor_hz_requested", "Gevraagd"),
            line=dict(color=c.COLORS["target"], dash="dot", shape="hv"),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["compressor_hz"],
            name=data.label("compressor_hz", "Werkelijk"),
            line=dict(color=c.COLORS["hz"], shape="hv"),
            fill="tozeroy",
        )
    )
    fig.update_yaxes(title_text="Hz", rangemode="tozero")
    c.mark(fig, data.marks(since))
    c.show(c.layout(fig, height=320))
    st.caption(
        "Na een start loopt de compressor rustig op naar de gevraagde frequentie; dat is normaal. Blijft de "
        "werkelijke frequentie langer onder de gevraagde, dan begrenst iets de compressor, bijvoorbeeld een "
        "stroomlimiet, SG Ready-blokkering of de beveiliging van het buitendeel."
    )


def refrigerant(data: c.Data, since: int) -> None:
    """Temperatures in the refrigerant circuit over time, for diagnosis."""
    roles = [role for role, _, _ in REFRIGERANT if data.has(role)]
    if not roles:
        return
    since = max(since, int(time.time() - 7 * 86400))
    pressures = [r for r in ("condenser_pressure", "low_pressure") if data.has(r)]
    df = data.series([*roles, *pressures, "compressor_hz", "outdoor_temp", "supply_temp"], since)
    if df.empty:
        return
    st.subheader("Koudemiddelcircuit")
    st.caption(
        "Voor gevorderden. Het koudemiddel haalt in de verdamper warmte uit de buitenlucht, de compressor perst het "
        "samen tot het heet is (persgas), en in de condensor geeft het die warmte af aan het verwarmingswater."
    )
    running = df["compressor_hz"] > 0 if "compressor_hz" in df else pd.Series(True, index=df.index)
    on = df[running]
    sat = saturation(data, on)
    col = st.columns(4)
    if sat is not None:
        evap, cond = sat
        if "suction_gas_temp" in on and evap is not None:
            col[0].metric(
                "Oververhitting",
                f"{c.nl((on['suction_gas_temp'] - evap).median())} K",
                help="Zuiggas min de verdampingstemperatuur, uitgerekend uit de lagedruk. Mediaan terwijl de "
                "compressor draait. Meestal tussen 3 en 10 K; veel hoger kan op te weinig koudemiddel wijzen.",
            )
        if "liquid_line_temp" in on and cond is not None:
            col[3].metric(
                "Onderkoeling",
                f"{c.nl((cond - on['liquid_line_temp']).median())} K",
                help="Condensatietemperatuur, uitgerekend uit de hogedruk, min de vloeistofleiding. Mediaan terwijl "
                "de compressor draait. Een paar kelvin is normaal; rond 0 kan op te weinig koudemiddel wijzen.",
            )
    elif {"suction_gas_temp", "evaporator_temp"} <= set(on) and not on.empty:
        superheat = (on["suction_gas_temp"] - on["evaporator_temp"]).median()
        col[0].metric(
            "Zuiggas − verdamper",
            f"{c.nl(superheat)} K",
            help="Mediaan terwijl de compressor draait. Een indicatie van de oververhitting, geen meting: "
            "daarvoor is de verdampingsdruk nodig.",
        )
    if {"condenser_temp", "supply_temp"} <= set(on) and not on.empty:
        col[1].metric(
            "Condensor − aanvoer",
            f"{c.nl((on['condenser_temp'] - on['supply_temp']).median())} K",
            help="Mediaan terwijl de compressor draait: hoe dicht de condensor bij de aanvoer komt.",
        )
    if "discharge_temp" in on and not on.empty:
        col[2].metric("Hoogste persgas", f"{c.nl(on['discharge_temp'].max(), 0)} °C", help="In de getoonde periode")
    df = a.thin(df)
    fig = go.Figure()
    for role, name, color in REFRIGERANT:
        if role in df:
            fig.add_trace(go.Scatter(x=df.index, y=df[role], name=data.label(role, name), line=dict(color=color)))
    if "outdoor_temp" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["outdoor_temp"],
                name=data.label("outdoor_temp", "Buiten"),
                line=dict(color=c.COLORS["outdoor"], dash="dot"),
            )
        )
    if "compressor_hz" in df:
        c.shade(fig, a.runs(df["compressor_hz"] > 0, c.max_gap_s()).tail(200), c.COLORS["hz"], "compressor aan")
    fig.update_yaxes(title_text="°C")
    marks = data.marks(since)
    c.mark(fig, marks)
    c.show(c.layout(fig, height=400))
    pressure_chart(data, df, marks)
    st.caption(
        "Voor diagnose: een persgastemperatuur die over weken oploopt bij gelijk weer, of een verdamper die steeds "
        "verder onder de buitentemperatuur zakt (ijs, vuil), is reden om het buitendeel te laten bekijken. "
        "Waarden gelden alleen terwijl de compressor draait (oranje achtergrond)."
    )


def saturation(data: c.Data, on: pd.DataFrame) -> tuple[pd.Series | None, pd.Series | None] | None:
    """Evaporating and condensing temperature from the pressures, when the profile names the refrigerant."""
    ref = data.profile.refrigerant
    if ref is None or on.empty or not ({"low_pressure", "condenser_pressure"} & set(on)):
        return None
    gauge = ref.pressure == "gauge"

    def temp(role: str) -> pd.Series | None:
        if role not in on:
            return None
        return pd.Series(saturation_temp(ref.name, on[role].to_numpy(), gauge), index=on.index)

    return temp("low_pressure"), temp("condenser_pressure")


def pressure_chart(data: c.Data, df: pd.DataFrame, marks: pd.DataFrame) -> None:
    roles = [(r, n, col) for r, n, col in PRESSURES if r in df]
    if not roles:
        return
    fig = go.Figure()
    for role, name, color in roles:
        fig.add_trace(go.Scatter(x=df.index, y=df[role], name=data.label(role, name), line=dict(color=color)))
    if "compressor_hz" in df:
        c.shade(fig, a.runs(df["compressor_hz"] > 0, c.max_gap_s()).tail(200), c.COLORS["hz"], "compressor aan")
    ref = data.profile.refrigerant
    unit = "bar" if ref is None else ("bar (overdruk)" if ref.pressure == "gauge" else "bar (absoluut)")
    fig.update_yaxes(title_text=unit, rangemode="tozero")
    c.mark(fig, marks)
    c.show(c.layout(fig, height=300, title="Drukken in het koudemiddelcircuit"))
    if ref is not None:
        st.caption(
            f"Koudemiddel {ref.name}. Oververhitting en onderkoeling hierboven zijn uit deze drukken berekend met de "
            "dampspanningstabel van het koudemiddel."
        )

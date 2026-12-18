"""Overzicht: how efficiently the installation ran lately, against the period before, and week by week.

These are indicators, not a COP: HeatZIE has no heat measurement. They come from the day summaries and are made
comparable across weather with degree days. Every figure says which page explains it.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

PERIODS = {"Week": 7, "Maand": 30}
PREVIOUS = "periode ervoor"
AGAINST = {PREVIOUS: 0, "vorig jaar": 1}  # years back
ABSOLUTE = ("outdoor_mean", "lift")  # temperatures: the change in K says more than a percentage


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


# (figure, label, how to show it, lower is better: True/False/None, url path of the page that explains it, help)
FIGURES: list[tuple[str, str, object, bool | None, str, str]] = [
    (
        "cost_per_day",
        "Kosten per dag",
        lambda v: c.euro(v),
        None,
        "energie",
        "Elektra per dag maal het ingestelde tarief. Hangt sterk af van het weer; vergelijk per graaddag hiernaast.",
    ),
    (
        "kwh_heat_per_degree_day",
        "kWh verwarming / graaddag",
        lambda v: c.nl(v, 2),
        True,
        "energie",
        "Elektra voor verwarming gedeeld door de graaddagen: hoeveel stroom een graad kou kost. Vergelijkbaar tussen "
        "warme en koude weken.",
    ),
    (
        "compressor_h_per_degree_day",
        "Compressoruren / graaddag",
        lambda v: c.nl(v, 2),
        True,
        "compressor",
        "Looptijd per graaddag; zonder elektrameting de beste maat voor het verbruik.",
    ),
    (
        "lift",
        "Lift tijdens verwarmen",
        lambda v: f"{c.nl(v)} K",
        True,
        "stooklijn",
        "Aanvoer min buitentemperatuur terwijl de compressor het huis verwarmt, gewogen naar looptijd. Hoe lager, "
        "hoe makkelijker de compressor het heeft: elke graad minder scheelt ruwweg 2 à 3% stroom. Een lagere "
        "stooklijn verlaagt de lift.",
    ),
    (
        "dhw_share",
        "Aandeel warm water",
        _pct,
        None,
        "boiler",
        "Deel van de elektra dat naar warm water ging (naar de prioriteit van de pomp).",
    ),
    (
        "aux_share_energy",
        "Bijverwarming (schatting)",
        _pct,
        True,
        "graadminuten",
        "Trap-uren bijverwarming × het ingestelde vermogen per trap, gedeeld door alle elektra. Een schatting.",
    ),
    (
        "aux_share_time",
        "Bijverwarming (looptijd)",
        _pct,
        True,
        "graadminuten",
        "Uren bijverwarming tegen uren compressor plus bijverwarming: aandeel in tijd, niet in energie.",
    ),
    (
        "short_run_share",
        "Korte runs (< 10 min)",
        _pct,
        True,
        "compressor",
        "Deel van de compressorruns dat korter was dan 10 minuten (pendelen). Kost slijtage en rendement.",
    ),
    (
        "starts_per_hour",
        "Starts per draaiuur",
        lambda v: c.nl(v, 2),
        True,
        "compressor",
        "Hoe vaak de compressor start per uur dat hij draait. Lager is rustiger.",
    ),
    (
        "defrost_share",
        "Ontdooitijd",
        _pct,
        True,
        "ontdooien",
        "Tijd ontdooien als deel van de looptijd van de compressor. Hoort vooral rond 0 tot +5 °C op te lopen.",
    ),
    (
        "outdoor_mean",
        "Buiten gemiddeld",
        lambda v: f"{c.nl(v)} °C",
        None,
        "",
        "Ter vergelijking: het weer in de periode.",
    ),
]


def render() -> None:
    st.header("Overzicht")
    intro(
        "Hoe zuinig de installatie de laatste tijd liep, tegen de periode ervoor. Per graaddag, zodat een koude week "
        "niet als slechte week telt. Groen is beter, rood slechter; houd de muis op een (?) voor uitleg.",
        HELP["degree_days"] + "\n\n" + HELP["kwh_per_degree_day"] + "\n\n" + HELP["cop"],
    )
    data = c.Data.load()
    s = c.settings()
    left, right = st.columns(2)
    with left:
        choice = st.segmented_control("Periode", list(PERIODS), default="Week", key="overview_period") or "Week"
    with right:
        against = (
            st.segmented_control("Vergelijk met", list(AGAINST), default=PREVIOUS, key="overview_against") or PREVIOUS
        )
    n = PERIODS[choice]
    now = time.time()
    today = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    days = data.daily(int((today - pd.DateOffset(days=max(2 * n, 7 * 27), years=AGAINST[against])).timestamp()))
    if days.empty:
        st.info("Nog geen dagoverzichten. Ze verschijnen na de eerste volledige dag met metingen.")
        return
    finished = days[days.index < today]
    current = a.complete_days(finished[finished.index >= today - pd.DateOffset(days=n)])
    if AGAINST[against]:  # the same days a year earlier
        lo, hi = today - pd.DateOffset(days=n, years=1), today - pd.DateOffset(years=1)
    else:  # the days just before
        lo, hi = today - pd.DateOffset(days=2 * n), today - pd.DateOffset(days=n)
    previous = a.complete_days(finished[(finished.index >= lo) & (finished.index < hi)])
    what = "dezelfde dagen vorig jaar" if AGAINST[against] else f"de {n} dagen ervoor"
    ref = "t.o.v. vorig jaar" if AGAINST[against] else "t.o.v. ervoor"
    now_f = a.period_figures(current, s.degree_day_base, s.aux_step_kw)
    before_f = a.period_figures(previous, s.degree_day_base, s.aux_step_kw)
    if s.tariff_eur_kwh:
        for f in (now_f, before_f):
            f["cost_per_day"] = f["kwh_per_day"] * s.tariff_eur_kwh
    if current.empty:
        st.caption(f"Nog geen volledig gemeten dag in de laatste {n} dagen.")
    elif previous.empty:
        st.caption(
            f"Laatste {n} dagen ({len(current)} volledig gemeten). Nog geen volledig gemeten dagen om mee te "
            f"vergelijken ({what}). Graaddagen met basis {c.nl(s.degree_day_base, 1)} °C: "
            f"{c.nl(now_f['degree_days'], 0)}."
        )
    else:
        st.caption(
            f"Laatste {n} dagen ({len(current)} volledig gemeten) tegen {what} ({len(previous)} volledig). "
            f"Graaddagen met basis {c.nl(s.degree_day_base, 1)} °C: {c.nl(now_f['degree_days'], 0)} tegen "
            f"{c.nl(before_f['degree_days'], 0)}."
        )

    weather(finished, current, today, n, bool(AGAINST[against]))

    from heatzie.ui.pages import VIEWS, link  # late: pages imports the views

    shown = [f for f in FIGURES if pd.notna(now_f.get(f[0]))]
    if s.aux_step_kw and pd.notna(now_f.get("aux_share_energy")):
        shown = [f for f in shown if f[0] != "aux_share_time"]  # the energy share says more
    cols = st.columns(3)
    for i, (key, label, show, lower_better, page, help_) in enumerate(shown):
        value, before = now_f[key], before_f.get(key)
        delta = None
        if key in ABSOLUTE and pd.notna(before):
            delta = f"{c.nl(value - before, 1, sign=True)} K {ref}"
        elif pd.notna(before) and before:
            delta = f"{(value - before) / abs(before) * 100:+.0f}% {ref}"
        with cols[i % 3]:
            st.metric(
                label,
                show(value),
                delta=delta,
                delta_color="off" if lower_better is None else ("inverse" if lower_better else "normal"),
                help=help_,
                border=True,
            )
            if page in VIEWS:
                link(page, "Meer", ":material/arrow_forward:")
    if not s.aux_step_kw and pd.notna(now_f.get("aux_share_time")):
        st.caption("Vul op Instellingen het vermogen per ELK-trap in om de bijverwarming in kWh te schatten.")

    weekly(data, days, s)


REFERENCE_WEEKS = 8  # the line for "the period before" comes from this many weeks: one week is too narrow for a line
AROUND_WEEKS = 4  # for "last year": this many weeks on either side of the same days a year earlier


def weather(finished: pd.DataFrame, current: pd.DataFrame, today: pd.Timestamp, n: int, last_year: bool) -> None:
    """The current days against what the weather would have asked, by the signature line of a longer reference."""
    key = c.weather_key(current)
    if key is None or current.empty:
        return
    start = today - pd.DateOffset(days=n)
    if last_year:
        lo = start - pd.DateOffset(years=1, weeks=AROUND_WEEKS)
        hi = today - pd.DateOffset(years=1) + pd.DateOffset(weeks=AROUND_WEEKS)
        against = "vorig jaar rond deze tijd"
    else:
        lo, hi = start - pd.DateOffset(weeks=REFERENCE_WEEKS), start
        against = f"in de {REFERENCE_WEEKS} weken ervoor"
    reference = a.complete_days(finished[(finished.index >= lo) & (finished.index < hi)])
    result = a.weather_expected(reference, current, key)
    if result is None:
        st.caption(
            f"Verbruik tegen het weer verschijnt zodra er {against} minstens een week aan volledige stookdagen is, "
            "met genoeg verschil in buitentemperatuur om een lijn door te trekken."
        )
        return
    c.weather_metric(result, key, against)


def weekly(data: c.Data, days: pd.DataFrame, s) -> None:
    weeks = a.per_week(days, s.degree_day_base, s.aux_step_kw)
    if len(weeks) < 2:
        return
    st.subheader("Per week")
    y1 = "kwh_heat_per_degree_day" if weeks["kwh_heat_per_degree_day"].notna().any() else "compressor_h_per_degree_day"
    name, title = (
        ("kWh verwarming per graaddag", "Elektra voor verwarming per graaddag")
        if y1.startswith("kwh")
        else ("compressoruren per graaddag", "Compressoruren per graaddag")
    )
    labels = [f"wk {d.isocalendar().week} ({d:%d-%m})" for d in weeks.index]
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Bar(x=labels, y=weeks[y1], name=name, marker_color=c.COLORS["power"]))
    if weeks["lift"].notna().any():
        fig.add_trace(
            go.Scatter(x=labels, y=weeks["lift"], name="lift (K)", mode="lines+markers", line=dict(color="#d9480f")),
            secondary_y=True,
        )
        fig.update_yaxes(title_text="K", secondary_y=True, showgrid=False, rangemode="tozero")
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=weeks["outdoor_mean"],
            name="buiten (°C)",
            mode="lines",
            line=dict(color=c.COLORS["outdoor"], dash="dot"),
        ),
        secondary_y=True,
    )
    fig.update_yaxes(title_text=name.split(" per")[0], secondary_y=False, rangemode="tozero")
    c.mark(fig, data.marks(int(weeks.index[0].timestamp())), c.in_bins(weeks.index, labels, pd.DateOffset(weeks=1)))
    c.show(c.layout(fig, height=340, title=f"{title} en lift, per week"))
    st.caption(
        "Alleen weken met minstens vier volledig gemeten dagen. Een stijgende balk bij gelijk weer wijst op iets dat "
        "slechter loopt (instelling, vervuild filter, ijs); vergelijk met de pagina Wijzigingen."
    )

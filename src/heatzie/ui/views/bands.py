"""Per temperatuur: the same kind of day in two periods side by side, band by band of outdoor temperature.

An average over a period hides whether the installation got worse: a colder month simply asks more. Within one band
of outdoor temperature the days ask about the same, so a longer run, a higher supply temperature or more defrosting
there says something about the installation (a setting, a dirty filter, ice), not about the weather.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

PERIODS = {"4 weken": 28, "8 weken": 56, "12 weken": 84}
PREVIOUS = "periode ervoor"
AGAINST = {PREVIOUS: 0, "vorig jaar": 1}  # years back
MIN_DAYS = 2  # fewer complete days in a band than this on either side: no comparison there
THRESHOLD = 0.05  # a relative change smaller than this is "gelijk"
THRESHOLD_K = 0.5  # the same for temperatures, in K
THRESHOLD_POINTS = 0.01  # the same for shares: 1 percentage point
TEMPERATURES = ("lift", "supply_heating_mean", "outdoor_mean")
# Shares compare as a difference in percentage points: 1% against 1.1% is not 10% worse.
SHARES = ("short_run_share", "defrost_share", "aux_share_time", "dhw_share")


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


# (figure, label, how to show it, lower is better: True/False/None, help)
FIGURES: list[tuple[str, str, object, bool | None, str]] = [
    (
        "kwh_per_day",
        "kWh per dag",
        lambda v: c.nl(v, 1),
        True,
        "Elektra per dag. Binnen één band vraagt het weer ongeveer evenveel, dus hier is minder echt zuiniger.",
    ),
    (
        "log_cop",
        "COP (schatting pomp)",
        lambda v: c.nl(v, 2),
        False,
        HELP["estimated_cop"],
    ),
    (
        "minutes_per_start",
        "Minuten per start",
        lambda v: c.nl(v, 0),
        False,
        "Hoe lang de compressor gemiddeld draait per start. Langer is rustiger en zuiniger.",
    ),
    (
        "short_run_share",
        "Korte runs (< 10 min)",
        _pct,
        True,
        "Deel van de compressorruns dat korter was dan 10 minuten (pendelen).",
    ),
    (
        "supply_heating_mean",
        "Aanvoer tijdens verwarmen",
        lambda v: f"{c.nl(v)} °C",
        True,
        "Gemiddelde aanvoertemperatuur terwijl de compressor het huis verwarmt. Lager bij dezelfde kou is zuiniger, "
        "zolang het binnen warm genoeg blijft.",
    ),
    (
        "lift",
        "Lift tijdens verwarmen",
        lambda v: f"{c.nl(v)} K",
        True,
        HELP["lift"],
    ),
    (
        "defrost_share",
        "Ontdooitijd",
        _pct,
        True,
        HELP["defrost"] + " Meer ontdooitijd bij dezelfde temperatuur kan op een vervuilde verdamper wijzen, of op "
        "vochtiger weer.",
    ),
    (
        "aux_share_time",
        "Bijverwarming (looptijd)",
        _pct,
        True,
        "Uren bijverwarming tegen uren compressor plus bijverwarming. " + HELP["aux_heater"],
    ),
    (
        "dhw_share",
        "Aandeel warm water",
        _pct,
        None,
        "Deel van de elektra dat naar warm water ging. Ter vergelijking: meer warm water maakt een dag duurder.",
    ),
    (
        "outdoor_mean",
        "Buiten gemiddeld",
        lambda v: f"{c.nl(v)} °C",
        None,
        "Gemiddelde buitentemperatuur van de dagen in de band, om te zien of ze echt vergelijkbaar waren.",
    ),
]
LABELS = {key: label for key, label, *_ in FIGURES}


def render() -> None:
    st.header("Per temperatuur")
    intro(
        "Dezelfde soort dag in twee periodes naast elkaar, per band buitentemperatuur. Zo zie je of de installatie bij "
        "dezelfde kou anders is gaan lopen, los van of het een koude of zachte maand was.",
        "Elke volledig gemeten stookdag valt in een band van zijn gemiddelde buitentemperatuur. Per band staan de "
        "cijfers van nu naast die van de vergelijkingsperiode. Een band telt pas mee met minstens "
        f"{MIN_DAYS} dagen aan beide kanten. Groen is beter, rood slechter; verschillen onder "
        f"{THRESHOLD * 100:.0f}%, {c.nl(THRESHOLD_K)} K of {THRESHOLD_POINTS * 100:.0f} procentpunt gelden als "
        "gelijk. Aandelen (zoals ontdooitijd) vergelijken in procentpunten: van 1% naar 2% is +1 %-punt.\n\n"
        + HELP["estimated_cop"],
    )
    data = c.Data.load()
    s = c.settings()
    left, right = st.columns(2)
    with left:
        choice = st.segmented_control("Periode", list(PERIODS), default="8 weken", key="bands_period") or "8 weken"
    with right:
        against = st.segmented_control("Vergelijk met", list(AGAINST), default=PREVIOUS, key="bands_against")
        against = against or PREVIOUS
    n, years = PERIODS[choice], AGAINST[against]
    today = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    start = today - pd.DateOffset(days=n)
    if years:
        lo, hi = start - pd.DateOffset(years=1), today - pd.DateOffset(years=1)
    else:
        lo, hi = start - pd.DateOffset(days=n), start
    days = data.daily(int(lo.timestamp()))
    if days.empty:
        st.info("Nog geen dagoverzichten. Ze verschijnen na de eerste volledige dag met metingen.")
        return
    current = days[(days.index >= start) & (days.index < today)]
    previous = days[(days.index >= lo) & (days.index < hi)]
    now_b = a.per_band(current, s.degree_day_base, s.aux_step_kw)
    before_b = a.per_band(previous, s.degree_day_base, s.aux_step_kw)
    what = "dezelfde weken vorig jaar" if years else f"de {choice} ervoor"
    st.caption(
        f"Laatste {choice}: {int(now_b['days'].sum())} volledig gemeten stookdagen, tegen {what}: "
        f"{int(before_b['days'].sum())}."
    )
    change = a.band_change(now_b, before_b, TEMPERATURES + SHARES, MIN_DAYS)
    shown = [f for f in FIGURES if now_b[f[0]].notna().any() or before_b[f[0]].notna().any()]
    if not shown or not change.notna().any().any():
        st.info(
            f"Nog geen band met minstens {MIN_DAYS} volledige stookdagen in beide periodes. Kies een langere periode "
            "of kom terug als er meer dagen gemeten zijn."
        )
        if now_b["days"].sum() == 0:
            return
    chart(now_b, before_b, shown, what)
    table(now_b, before_b, change, shown)


def chart(now_b: pd.DataFrame, before_b: pd.DataFrame, shown: list, what: str) -> None:
    keys = [f[0] for f in shown if f[0] != "outdoor_mean"]
    if not keys:
        return
    key = st.selectbox("Cijfer", keys, format_func=LABELS.get, key="bands_figure")
    show = next(f for f in shown if f[0] == key)
    scale = 100 if show[2] is _pct else 1
    fig = go.Figure()
    for frame, name, color in ((before_b, what, "#adb5bd"), (now_b, "nu", c.COLORS["power"])):
        enough = frame["days"] >= MIN_DAYS
        fig.add_trace(
            go.Bar(
                x=list(frame.index),
                y=(frame[key] * scale).where(enough),
                name=name,
                marker_color=color,
                customdata=frame["days"],
                hovertemplate="%{x}: %{y:.2f} (%{customdata:.0f} dagen)<extra>" + name + "</extra>",
            )
        )
    fig.update_xaxes(title_text="gemiddelde buitentemperatuur van de dag")
    fig.update_yaxes(title_text=show[1] + (" (%)" if scale == 100 else ""), rangemode="tozero")
    c.show(c.layout(fig, height=340, barmode="group", title=f"{show[1]} per band buitentemperatuur"))
    st.caption(show[4] + f" Een band met minder dan {MIN_DAYS} volledige dagen blijft leeg.")


def _verdict(key: str, delta: float, lower_better: bool | None) -> str:
    if pd.isna(delta) or lower_better is None:
        return ""
    limit = THRESHOLD_K if key in TEMPERATURES else THRESHOLD_POINTS if key in SHARES else THRESHOLD
    if abs(delta) < limit:
        return "same"
    return "better" if (delta < 0) == lower_better else "worse"


def _change(key: str, delta: float) -> str:
    value, digits, unit = (
        (delta, 1, " K") if key in TEMPERATURES else (delta * 100, 0, " %-punt" if key in SHARES else "%")
    )
    text = c.nl(value, digits, sign=True)
    return (text[1:] if text.strip("+-0,") == "" else text) + unit  # no sign on a change that rounds to zero


STYLE = {"better": "color: #2b8a3e", "worse": "color: #c92a2a", "same": "", "": ""}


def table(now_b: pd.DataFrame, before_b: pd.DataFrame, change: pd.DataFrame, shown: list) -> None:
    """Figures as rows, bands as columns; each cell is now, the reference and the change, coloured by verdict."""
    bands = [b for b in now_b.index if now_b.loc[b, "days"] or before_b.loc[b, "days"]]
    if not bands:
        return
    st.subheader("Alle cijfers per band")
    text: dict[str, list[str]] = {b: [] for b in bands}
    style: dict[str, list[str]] = {b: [] for b in bands}
    rows = ["Dagen (nu · toen)"]
    for b in bands:
        text[b].append(f"{now_b.loc[b, 'days']:.0f} · {before_b.loc[b, 'days']:.0f}")
        style[b].append("")
    for key, label, show, lower_better, _ in shown:
        rows.append(label)
        for b in bands:
            now_v, before_v = now_b.loc[b, key], before_b.loc[b, key]
            delta = change.loc[b, key] if key in change else float("nan")
            if pd.isna(now_v) and pd.isna(before_v):
                cell = "–"
            else:
                cell = f"{'–' if pd.isna(now_v) else show(now_v)} · {'–' if pd.isna(before_v) else show(before_v)}"
                if pd.notna(delta):
                    cell += f" ({_change(key, delta)})"
            text[b].append(cell)
            style[b].append(STYLE[_verdict(key, delta, lower_better)])
    df = pd.DataFrame({"Cijfer": rows, **text})
    css = pd.DataFrame({"Cijfer": [""] * len(rows), **style})
    help_ = {"Cijfer": "Elk cijfer als nu · vergelijkingsperiode (verschil)."}
    help_ |= {b: f"Dagen met een gemiddelde buitentemperatuur van {b}." for b in bands}
    c.table(
        df.style.apply(lambda _: css, axis=None),
        help=help_,
        hide_index=True,
        width="stretch",
        height=38 + 35 * len(rows),  # every row in view, no scrolling
    )
    st.caption(
        "Per cel: nu · toen (verschil). Groen is beter, rood slechter; zonder kleur is het gelijk of is hoger of "
        "lager hier niet beter of slechter. Zon, wind, bezoek en een andere wijziging tellen ook mee: lees het als "
        "aanwijzing, niet als bewijs. De uitleg per cijfer staat bij de grafiek hierboven."
    )

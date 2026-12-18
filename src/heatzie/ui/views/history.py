"""Historie: a season at a glance (1 July to 30 June), month by month, against the season before, with a CSV export.

Everything comes from the day summaries, which are kept without an end date, so seasons stay comparable after the
raw samples and 5-minute averages are gone. Only complete days count in totals and figures.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from heatzie import analysis as a
from heatzie import daily
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

TILE_HELP = {
    "kwh": "Elektra van de warmtepomp over de volledig gemeten dagen van het seizoen.",
    "degree_days": HELP["degree_days"],
    "kwh_heat_per_degree_day": HELP["kwh_per_degree_day"],
    "compressor_h": "Uren dat de compressor draaide, voor verwarmen en warm water samen.",
    "aux_kwh": "Geschat uit de trap-uren van de bijverwarming en het vermogen per trap op Instellingen. "
    + HELP["aux_heater"],
    "aux_h": "Uren dat de bijverwarming aan stond. " + HELP["aux_heater"],
    "dhw_share": "Deel van de elektra dat naar warm water ging.",
    "starts": "Hoe vaak de compressor startte. Minder starts bij dezelfde warmtevraag is rustiger voor de compressor.",
    "defrosts": HELP["defrost"],
    "lift": HELP["lift"],
}

# Per month only fully measured days count, like everywhere on this page.
MONTH_HELP = {
    "Maand": "De kalendermaand.",
    "Dagen": "Aantal volledig gemeten dagen in deze maand; alleen die tellen mee.",
    "Buiten (°C)": "Gemiddelde buitentemperatuur over die dagen.",
    "Graaddagen": "Hoe koud de maand was, opgeteld per dag. " + HELP["degree_days"],
    "kWh": "Elektriciteit die de warmtepomp in deze maand gebruikte.",
    "kWh verw. / graaddag": "Elektra voor verwarmen (zonder warm water) gedeeld door de graaddagen. Zo vergelijk je "
    "maanden los van het weer: lager is zuiniger.",
    "Warm water (%)": "Deel van de elektra dat naar warm water ging.",
    "Compressor (uur)": "Uren dat de compressor draaide, voor verwarmen en warm water samen.",
    "ELK (uur)": "Uren dat de elektrische bijverwarming aan stond. Minder is beter.",
    "Starts": "Hoe vaak de compressor startte.",
    "Korte runs (%)": "Deel van de compressorstarts dat binnen 10 minuten weer stopte (pendelen). Lager is beter "
    "voor de compressor.",
    "Ontdooiingen": "Hoe vaak het buitendeel ontdooide.",
    "Lift (K)": HELP["lift"] + " Gemiddeld over de uren dat de compressor verwarmde.",
    "Kosten (€)": "kWh keer het stroomtarief dat je op Instellingen invulde.",
}

MONTHS_NL = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def render() -> None:
    st.header("Historie")
    intro(
        "Het hele stookseizoen in één oogopslag, maand voor maand en tegen het seizoen ervoor. Kijk hier om te zien of "
        "de installatie dit jaar zuiniger loopt dan vorig jaar, los van het weer.",
        "Een seizoen loopt van 1 juli tot 30 juni: één stookseizoen met de zomer ervoor. Alles komt uit de "
        "dagoverzichten, die HeatZIE onbeperkt bewaart; alleen volledig gemeten dagen tellen mee.\n\n"
        + HELP["degree_days"]
        + " "
        + HELP["kwh_per_degree_day"],
    )
    data = c.Data.load()
    s = c.settings()
    first = data.store.daily("0000-01-01")
    if not first:
        st.info("Nog geen dagoverzichten. Ze verschijnen na de eerste volledige dag met metingen.")
        return
    days = data.daily(int(pd.Timestamp(first[0][0]).tz_localize(c.tz()).timestamp()))
    now = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    days = days[days.index < now.normalize()]  # finished days only
    if days.empty:
        st.info("Nog geen volledige dag.")
        return
    seasons = sorted({a.season_start(d) for d in days.index}, reverse=True)
    labels = {a.season_label(x): x for x in seasons}
    choice = st.selectbox("Seizoen", list(labels), key="history_season")
    start = labels[choice]
    end = start + pd.DateOffset(years=1)
    season = days[(days.index >= start) & (days.index < end)]
    previous = days[(days.index >= start - pd.DateOffset(years=1)) & (days.index < start)]

    summary(season, previous, s)
    weather(season, previous)
    pace(season, previous, start, now.normalize(), s)
    months(season, s, data.marks(int(start.timestamp())))
    changes(data, start, end)
    export(season, choice)


def summary(season: pd.DataFrame, previous: pd.DataFrame, s) -> None:
    now_t = a.totals(season, s.degree_day_base, s.aux_step_kw)
    before = a.totals(previous, s.degree_day_base, s.aux_step_kw) if not previous.empty else {}
    complete = int(now_t["days"])
    st.caption(f"{complete} volledig gemeten dagen in dit seizoen, van {len(season)} dagen met metingen.")

    def delta(key: str, lower_better: bool | None) -> dict:
        b = before.get(key)
        if b is None or pd.isna(b) or not b or pd.isna(now_t.get(key)):
            return {}
        return {
            "delta": f"{(now_t[key] - b) / abs(b) * 100:+.0f}% t.o.v. vorig seizoen",
            "delta_color": "off" if lower_better is None else ("inverse" if lower_better else "normal"),
        }

    tiles = [
        ("kwh", "Elektra", lambda v: f"{c.nl(v, 0)} kWh", None),
        ("degree_days", "Graaddagen", lambda v: c.nl(v, 0), None),
        ("kwh_heat_per_degree_day", "kWh verwarming / graaddag", lambda v: c.nl(v, 2), True),
        ("compressor_h", "Compressoruren", lambda v: c.nl(v, 0), None),
        (
            "aux_kwh" if s.aux_step_kw else "aux_h",
            "Bijverwarming (schatting)" if s.aux_step_kw else "Bijverwarming",
            None,
            True,
        ),
        ("dhw_share", "Aandeel warm water", lambda v: f"{v * 100:.0f}%", None),
        ("starts", "Compressorstarts", lambda v: c.nl(v, 0), None),
        ("defrosts", "Ontdooiingen", lambda v: c.nl(v, 0), None),
        ("lift", "Lift tijdens verwarmen", lambda v: f"{c.nl(v)} K", True),
    ]
    shown = [t for t in tiles if pd.notna(now_t.get(t[0]))]
    cols = st.columns(3)
    for i, (key, label, show, lower_better) in enumerate(shown):
        value = now_t[key]
        if key == "aux_kwh":
            text = f"{c.nl(value, 0)} kWh"
        elif key == "aux_h":
            text = f"{c.nl(value, 0)} uur"
        else:
            text = show(value)
        cols[i % 3].metric(label, text, border=True, help=TILE_HELP.get(key), **delta(key, lower_better))
    if s.tariff_eur_kwh and pd.notna(now_t["kwh"]):
        st.caption(
            f"Kosten bij {c.euro(s.tariff_eur_kwh, 3)} per kWh: {c.euro(now_t['kwh'] * s.tariff_eur_kwh, 0)} over de "
            "volledig gemeten dagen."
        )


ZOOM = 1.25  # the running season's chart shows this much beyond today's degree days


def _pct(change: float) -> str:
    """'+4%', '−3%', or 'gelijk' when it rounds to zero."""
    pct = round(change * 100)
    return f"{pct:+d}%" if pct else "gelijk"


def pace(season: pd.DataFrame, previous: pd.DataFrame, start: pd.Timestamp, today: pd.Timestamp, s) -> None:
    """This season's running total against last season's, at the same amount of cold; and for the running season,
    where it stands on today's date and an estimate for the whole season."""
    key = "kwh" if "kwh" in season and season["kwh"].notna().any() else "compressor_h"
    unit, digits = ("kWh", 0) if key == "kwh" else ("uur", 0)
    now_run = a.season_to_date(season, key, s.degree_day_base)
    before_run = a.season_to_date(previous, key, s.degree_day_base)
    if now_run.empty or now_run["degree_days"].iloc[-1] <= 0:
        return
    label, before_label = a.season_label(start), a.season_label(start - pd.DateOffset(years=1))
    st.subheader("Seizoen tot nu")
    fig = go.Figure()
    for run, name, color in ((before_run, before_label, "#adb5bd"), (now_run, label, c.COLORS["power"])):
        if run.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=run["degree_days"],
                y=run["value"],
                name=name,
                mode="lines",
                line=dict(color=color, width=3 if name == label else 2),
                customdata=[f"{d:%d-%m-%Y}" for d in run.index],
                hovertemplate="%{customdata}: %{x:.0f} graaddagen, %{y:.0f} " + unit + "<extra>" + name + "</extra>",
            )
        )
    fig.update_xaxes(title_text="graaddagen sinds 1 juli (opgeteld)", rangemode="tozero")
    fig.update_yaxes(title_text=f"{unit} sinds 1 juli (opgeteld)", rangemode="tozero")
    if start <= today < start + pd.DateOffset(years=1):  # running: zoom in on this season so far (double-click: all)
        x_max = now_run["degree_days"].iloc[-1] * ZOOM
        before_at = a.at_degree_days(before_run, x_max)
        if pd.isna(before_at):  # last season never got that cold (or there is none)
            before_at = before_run["value"].max() if not before_run.empty else 0.0
        y_max = max(float(now_run["value"].max()), float(before_at))
        if x_max > 0:
            fig.update_xaxes(range=[0, x_max])
            fig.update_yaxes(range=[0, y_max * 1.05])
    title = "Elektra" if key == "kwh" else "Compressoruren"
    c.show(c.layout(fig, height=360, title=f"{title} tegen graaddagen, opgeteld", hovermode="closest"))

    dd, value = now_run["degree_days"].iloc[-1], now_run["value"].iloc[-1]
    same_cold = a.at_degree_days(before_run, dd)
    text = (
        "Naar rechts is kouder, naar boven meer verbruik. Ligt de lijn van dit seizoen onder die van vorig seizoen, "
        "dan kostte dezelfde kou minder: zuiniger, los van het weer. Alleen volledig gemeten dagen tellen mee, in "
        "beide sommen."
    )
    if pd.notna(same_cold) and same_cold > 0:
        text += (
            f" Bij {c.nl(dd, 0)} graaddagen: {c.nl(value, digits)} {unit}, vorig seizoen bij evenveel kou "
            f"{c.nl(same_cold, digits)} {unit} ({_pct(value / same_cold - 1)})."
        )
    st.caption(text)

    running = start <= today < start + pd.DateOffset(years=1)
    if not running:
        return
    cols = st.columns(2)
    last_year = before_run[before_run.index < today - pd.DateOffset(years=1)] if not before_run.empty else before_run
    if not last_year.empty:
        cols[0].metric(
            f"Vorig seizoen t/m {today - pd.DateOffset(days=1):%d-%m}",
            f"{c.nl(last_year['value'].iloc[-1], digits)} {unit}",
            delta=f"{c.nl(last_year['degree_days'].iloc[-1], 0)} graaddagen (nu {c.nl(dd, 0)})",
            delta_color="off",
            help="Wat vorig seizoen tot dezelfde datum had gebruikt, en hoe koud het tot dan was. Zegt alleen iets "
            "samen met de graaddagen: een koudere herfst kost meer. Alleen volledig gemeten dagen tellen mee.",
            border=True,
        )
    forecast = a.season_forecast(season, previous, today, key)
    if forecast is None:
        cols[1].caption(
            "Een schatting voor het hele seizoen verschijnt zodra dit seizoen een lijn heeft (een week stookdagen "
            "met genoeg verschil in buitentemperatuur) en vorig seizoen de rest van het jaar gemeten is."
        )
        return
    cols[1].metric(
        "Hele seizoen (schatting)",
        f"{c.nl(forecast['total'], digits)} {unit}",
        delta=f"waarvan nog {c.nl(forecast['rest'], digits)} {unit}",
        delta_color="off",
        help="Wat dit seizoen tot nu gebruikte, plus de rest tot 30 juni: de energiesignatuur van dit seizoen, "
        "afgelezen bij het weer van vorig seizoen op dezelfde dagen. Een schatting: het weer wordt anders, en "
        "dagen zonder volledige meting tellen niet mee.",
        border=True,
    )
    if forecast["missing"]:
        n = int(forecast["missing"])
        cols[1].caption(
            f"{n} {'dag' if n == 1 else 'dagen'} van dit seizoen {'is' if n == 1 else 'zijn'} niet volledig gemeten "
            f"en {'telt' if n == 1 else 'tellen'} niet mee, dus het echte totaal ligt hoger."
        )


def weather(season: pd.DataFrame, previous: pd.DataFrame) -> None:
    """This season against what its weather would have asked last season: last season's signature line."""
    season, previous = a.complete_days(season), a.complete_days(previous)
    key = c.weather_key(season)
    if key is None or previous.empty:
        return
    c.weather_metric(a.weather_expected(previous, season, key), key, "vorig seizoen")


def months(season: pd.DataFrame, s, marks: pd.DataFrame) -> None:
    table = a.per_month(season, s.degree_day_base, s.aux_step_kw)
    if table.empty:
        return
    st.subheader("Per maand")
    labels = [f"{MONTHS_NL[m.month - 1]} {m.year}" for m in table.index]
    y = "kwh" if table["kwh"].notna().any() else "compressor_h"
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(x=labels, y=table[y], name="kWh" if y == "kwh" else "compressoruren", marker_color=c.COLORS["power"])
    )
    per_dd = "kwh_heat_per_degree_day" if y == "kwh" else "compressor_h_per_degree_day"
    fig.add_trace(
        go.Scatter(x=labels, y=table[per_dd], name="per graaddag", mode="lines+markers", line=dict(color="#d9480f")),
        secondary_y=True,
    )
    fig.update_yaxes(title_text="kWh" if y == "kwh" else "uur", secondary_y=False, rangemode="tozero")
    fig.update_yaxes(title_text="per graaddag", secondary_y=True, showgrid=False, rangemode="tozero")
    c.mark(fig, marks, c.in_bins(table.index, labels, pd.DateOffset(months=1)))
    c.show(c.layout(fig, height=320))

    columns = {
        "days": ("Dagen", 0),
        "outdoor_mean": ("Buiten (°C)", 1),
        "degree_days": ("Graaddagen", 0),
        "kwh": ("kWh", 0),
        "kwh_heat_per_degree_day": ("kWh verw. / graaddag", 2),
        "dhw_share": ("Warm water (%)", 0),
        "compressor_h": ("Compressor (uur)", 0),
        "aux_h": ("ELK (uur)", 1),
        "starts": ("Starts", 0),
        "short_run_share": ("Korte runs (%)", 0),
        "defrosts": ("Ontdooiingen", 0),
        "lift": ("Lift (K)", 1),
    }
    out = pd.DataFrame({"Maand": labels})
    for key, (name, digits) in columns.items():
        if key not in table or table[key].isna().all():
            continue
        values = table[key] * (100 if key in ("dhw_share", "short_run_share") else 1)
        out[name] = values.round(digits).to_numpy()
    if s.tariff_eur_kwh and "kWh" in out:
        out["Kosten (€)"] = (table["kwh"] * s.tariff_eur_kwh).round(0).to_numpy()
    c.table(out, help=MONTH_HELP, hide_index=True, width="stretch")


def changes(data: c.Data, start: pd.Timestamp, end: pd.Timestamp) -> None:
    found = data.setting_changes(int(start.timestamp()))
    found = found[found["time"] < end]
    notes = data.notes(int(start.timestamp()))
    notes = notes[notes["time"] < end]
    if found.empty and notes.empty:
        return
    st.subheader("Wijzigingen en notities")
    rows = [(t, text) for t, text in found[["time", "text"]].itertuples(index=False)]
    rows += [(t, f"notitie: {text}") for t, text in notes[["time", "text"]].itertuples(index=False)]
    rows.sort()
    c.table(
        pd.DataFrame({"Wanneer": [f"{t:%d-%m-%Y %H:%M}" for t, _ in rows], "Wat": [text for _, text in rows]}),
        help={
            "Wanneer": "Wanneer de instelling veranderde of de notitie hoort.",
            "Wat": "De gewijzigde instelling van de pomp (oud → nieuw), of je eigen notitie uit het logboek op "
            "Wijzigingen.",
        },
        hide_index=True,
        width="stretch",
        height=min(320, 38 + 35 * len(rows)),
    )


def export(season: pd.DataFrame, label: str) -> None:
    if season.empty:
        return
    out = season.rename(columns=daily.KEYS).dropna(axis=1, how="all")
    out.index = [f"{d:%Y-%m-%d}" for d in out.index]
    out.index.name = "Datum"
    st.download_button(
        "Dagoverzichten als CSV",
        out.to_csv(sep=";", decimal=",", float_format="%.3f").encode("utf-8-sig"),
        file_name=f"heatzie-seizoen-{label.replace('/', '-')}.csv",
        mime="text/csv",
        icon=":material/download:",
    )
    st.caption("Puntkomma's en decimale komma's, zodat Excel het in het Nederlands direct goed opent.")

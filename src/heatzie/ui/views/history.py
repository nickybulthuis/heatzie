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

"""Wijzigingen: when a setting of the pump changed, what followed, and the user's own logbook.

The collector logs every change of a setting (see ``heatzie.profiles.roles.SETTING_ROLES``). This page lists them,
draws each setting over time, and compares the days before a change with the days after it, per degree day so a
cold week after the change does not look like a worse setting. Notes ("filter cleaned") are kept forever and are
marked in the charts on the other pages too.
"""

from __future__ import annotations

import datetime as dt
import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie.profiles.roles import ROLES
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

PERIODS = {"30 dagen": 30, "1 jaar": 365, "alles": 365 * 50}
# Figure key -> (label, digits, better when lower: True/False, None when neither).
FIGURES: dict[str, tuple[str, int, bool | None]] = {
    "days": ("Volledige dagen", 0, None),
    "outdoor_mean": ("Buiten gemiddeld (°C)", 1, None),
    "degree_days_per_day": ("Graaddagen per dag", 1, None),
    "kwh_per_day": ("kWh per dag", 1, None),
    "kwh_per_degree_day": ("kWh per graaddag", 2, True),
    "kwh_heat_per_degree_day": ("kWh verwarming per graaddag", 2, True),
    "cost_per_degree_day": ("Kosten per graaddag (€)", 2, True),
    "compressor_h_per_degree_day": ("Compressoruren per graaddag", 2, True),
    "starts_per_day": ("Starts per dag", 1, True),
    "minutes_per_start": ("Minuten per start", 0, False),
    "aux_h_per_day": ("Bijverwarming uur per dag", 2, True),
    "supply_mean": ("Aanvoer gemiddeld (°C)", 1, True),
    "lift": ("Lift aanvoer − buiten tijdens verwarmen (K)", 1, True),
    "dhw_charges_per_day": ("Warmwaterladingen per dag", 1, None),
}
COMPARE_HELP = {
    "Cijfer": "Wat er vergeleken wordt. Cijfers per graaddag zijn gecorrigeerd voor het weer.",
    "Ervoor": "Gemiddelde over de volledige dagen vóór de wijziging.",
    "Erna": "Gemiddelde over de volledige dagen na de wijziging.",
    "Verschil": "Erna min ervoor.",
    "Oordeel": "Of het verschil gunstig is, met de verandering in procenten. Leeg: bij dit cijfer is hoger of lager "
    "niet beter of slechter.",
}
REFERENCE_WEEKS = 8  # the signature line before a change comes from this many weeks
WEATHER_WARNING_K = 3.0  # mean outdoor temperature differs this much: the comparison says little


def render() -> None:
    st.header("Wijzigingen")
    intro(
        "Heb je iets aan de pomp veranderd, zoals de stooklijn? Hier zie je of dat beter of slechter uitpakte: de "
        "dagen "
        "ervoor naast de dagen erna. Houd ook een logboek bij (filter schoongemaakt, monteur geweest).",
        "HeatZIE ziet elke wijziging van een instelling van de pomp vanzelf. Wijzigingen en notities staan ook als "
        "stippellijn in de grafieken op de andere pagina's.\n\n"
        "De vergelijking gaat per graaddag, zodat een koudere week na de wijziging niet als slechtere instelling "
        "telt. " + HELP["degree_days"],
    )
    data = c.Data.load()
    choice = st.segmented_control("Periode", list(PERIODS), default="1 jaar", key="changes_period") or "1 jaar"
    since = int(time.time() - PERIODS[choice] * 86400)
    changes = data.setting_changes(since)

    timeline(data, changes, since)
    st.subheader("Voor en na een wijziging")
    compare(data, changes)
    st.subheader("Logboek")
    logbook(data, since)
    if not any(r.is_setting for r in data.regs_usable()):
        st.caption("Deze pomp levert geen instellingen die HeatZIE kan lezen.")


def timeline(data: c.Data, changes: pd.DataFrame, since: int) -> None:
    if changes.empty:
        st.info(
            "Nog geen instellingen gewijzigd in deze periode. HeatZIE leest de instellingen elke tien minuten; "
            "een wijziging verschijnt hier daarna vanzelf."
        )
        return
    table = changes.assign(
        Wanneer=changes["time"].dt.strftime("%d-%m-%Y %H:%M"),
        Instelling=changes["name"],
        Was=changes["before_text"],
        Wordt=changes["after_text"],
    )
    c.table(
        table[["Wanneer", "Instelling", "Was", "Wordt"]].iloc[::-1],
        help={
            "Wanneer": "Wanneer HeatZIE de wijziging zag. Instellingen worden elke tien minuten gelezen, dus het kan "
            "tot tien minuten eerder zijn gebeurd.",
            "Instelling": "De instelling van de pomp die veranderde.",
            "Was": "De waarde vóór de wijziging.",
            "Wordt": "De nieuwe waarde.",
        },
        hide_index=True,
        width="stretch",
        height=min(360, 38 + 35 * len(table)),
    )
    # Each changed setting as a step line over the period, so you see how it went.
    roles = list(dict.fromkeys(changes["role"].dropna()))
    marks = data.marks(since)
    for role in roles:
        series = data.changes(role, since)
        if series.empty:
            continue
        now = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
        start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
        if series.index[0] < start:  # the value at the start of the period, logged before it
            series = pd.concat([pd.Series([series.iloc[0]], index=[start]), series[series.index >= start]])
        series = pd.concat([series, pd.Series([series.iloc[-1]], index=[now])])
        reg = data.reg(role)
        fig = go.Figure(
            go.Scatter(
                x=series.index,
                y=series.values,
                mode="lines",
                line=dict(shape="hv", color="#7048e8", width=2),
                name=ROLES.get(role, role),
            )
        )
        fig.update_yaxes(title_text=reg.unit if reg is not None and reg.unit else None)
        c.mark(fig, marks)
        c.show(c.layout(fig, height=200, title=ROLES.get(role, role), showlegend=False))


def compare(data: c.Data, changes: pd.DataFrame) -> None:
    notes = data.notes(0)
    options: list[tuple[str, pd.Timestamp]] = [
        (f"{t:%d-%m-%Y %H:%M} · {text}", t) for t, text in changes[["time", "text"]].itertuples(index=False)
    ]
    options += [
        (f"{t:%d-%m-%Y %H:%M} · notitie: {text}", t) for t, text in notes[["time", "text"]].itertuples(index=False)
    ]
    options.sort(key=lambda o: o[1], reverse=True)
    if not options:
        st.caption("Zodra er een wijziging of notitie is, vergelijk je hier de dagen ervoor met de dagen erna.")
        return
    cols = st.columns([3, 1])
    label = cols[0].selectbox(
        "Wijziging",
        [o[0] for o in options],
        key="compare_change",
        help="De wijziging of notitie waarvan je het effect wilt zien.",
    )
    n_days = cols[1].number_input(
        "Dagen ervoor en erna",
        3,
        60,
        7,
        key="compare_days",
        help="Hoeveel dagen voor en na de wijziging je vergelijkt. Meer dagen middelt het weer beter uit.",
    )
    at = dict(options)[label]
    since = int((at - pd.DateOffset(days=max(int(n_days), 7 * REFERENCE_WEEKS) + 1)).timestamp())
    days = data.daily(since)
    if days.empty:
        st.info("Nog geen dagoverzichten rond deze wijziging.")
        return
    s = c.settings()
    table = a.before_after(days, at, int(n_days), base=s.degree_day_base, aux_step_kw=s.aux_step_kw)
    if s.tariff_eur_kwh:
        table.loc["cost_per_degree_day"] = table.loc["kwh_per_degree_day"] * s.tariff_eur_kwh
    before_n, after_n = table.loc["days", "before"], table.loc["days", "after"]
    if not before_n or not after_n:
        st.info(
            f"Nog te weinig volledige dagen: {before_n:.0f} ervoor en {after_n:.0f} erna. "
            "De dag van de wijziging zelf telt niet mee."
        )
    shift = table.loc["outdoor_mean", "change"]
    if pd.notna(shift) and abs(shift) >= WEATHER_WARNING_K:
        st.warning(
            f"Het was na de wijziging gemiddeld {c.nl(abs(shift))} °C {'kouder' if shift < 0 else 'warmer'} dan "
            "ervoor. Cijfers per graaddag vangen een deel daarvan op, maar de vergelijking zegt minder."
        )
    rows = []
    for key, (name, digits, lower_better) in FIGURES.items():
        if key not in table.index:
            continue
        before, after, change = table.loc[key, ["before", "after", "change"]]
        if pd.isna(before) and pd.isna(after):
            continue
        verdict = ""
        if lower_better is not None and pd.notna(change) and abs(change) > 1e-9 and pd.notna(before) and before:
            better = (change < 0) == lower_better
            verdict = f"{'beter' if better else 'slechter'} ({change / abs(before) * 100:+.0f}%)"
        rows.append(
            {
                "Cijfer": name,
                "Ervoor": "–" if pd.isna(before) else c.nl(before, digits),
                "Erna": "–" if pd.isna(after) else c.nl(after, digits),
                "Verschil": "–" if pd.isna(change) else c.nl(change, digits, sign=True),
                "Oordeel": verdict,
            }
        )
    c.table(pd.DataFrame(rows), help=COMPARE_HELP, hide_index=True, width="stretch")
    weather(days, at, int(n_days))
    st.caption(
        "Alleen volledige dagen (minstens 90% gemeten), zonder de dag van de wijziging zelf. Graaddagen met basis "
        f"{c.nl(s.degree_day_base, 1)} °C. Een andere wijziging in dezelfde dagen, zon, wind of bezoek beïnvloeden "
        "het ook: lees het als aanwijzing, niet als bewijs."
    )


def weather(days: pd.DataFrame, at: pd.Timestamp, n_days: int) -> None:
    """The days after the change against what their weather would have asked before it: the signature line of the
    weeks before the change, read off at each day after. Less sensitive to a colder or warmer week than the table."""
    day = at.normalize()
    usable = a.complete_days(days)
    after = usable[(usable.index > day) & (usable.index <= day + pd.DateOffset(days=n_days))]
    key = c.weather_key(after)
    if key is None:
        return
    reference = usable[(usable.index < day) & (usable.index >= day - pd.DateOffset(weeks=REFERENCE_WEEKS))]
    result = a.weather_expected(reference, after, key)
    if result is None:
        st.caption(
            f"Verbruik tegen het weer verschijnt zodra de {REFERENCE_WEEKS} weken vóór de wijziging minstens een week "
            "aan volledige stookdagen hebben, met genoeg verschil in buitentemperatuur om een lijn door te trekken."
        )
        return
    c.weather_metric(result, key, f"in de {REFERENCE_WEEKS} weken vóór de wijziging")


def logbook(data: c.Data, since: int) -> None:
    # The fields get a fixed key and their default once, through session state: a default of "now" passed as
    # ``value`` changes every minute, which makes Streamlit see a new widget and throw away the time you set.
    if "note_day" not in st.session_state:
        now = _now()
        st.session_state["note_day"] = now.date()
        st.session_state["note_time"] = now.time().replace(second=0, microsecond=0)
    with st.form("note"):
        cols = st.columns([1, 1, 4])
        day = cols[0].date_input("Datum", key="note_day", format="DD-MM-YYYY")
        moment = cols[1].time_input("Tijd", key="note_time", step=60)
        text = cols[2].text_input(
            "Notitie", key="note_text", placeholder="bijv. filter schoongemaakt, radiatorkraan zolder open"
        )
        if st.form_submit_button("Toevoegen") and text.strip():
            data.store.add_note(_ts(day, moment), text)
            for key in ("note_day", "note_time", "note_text"):
                del st.session_state[key]
            st.rerun()
    notes = data.notes(since)
    if notes.empty:
        st.caption("Nog geen notities in deze periode.")
        return
    editing = st.session_state.get("note_editing")
    for note_id, when, text in notes.iloc[::-1].itertuples(index=False):
        note_id = int(note_id)
        if note_id == editing:
            edit_note(data, note_id, when, text)
            continue
        cols = st.columns([1, 5, 1, 1])
        cols[0].write(f"{when:%d-%m-%Y %H:%M}")
        cols[1].write(text)
        if cols[2].button("Bewerken", key=f"note_edit_{note_id}", type="tertiary"):
            st.session_state["note_editing"] = note_id
            st.rerun()
        if cols[3].button("Verwijderen", key=f"note_del_{note_id}", type="tertiary"):
            data.store.delete_note(note_id)
            st.rerun()


def edit_note(data: c.Data, note_id: int, when: pd.Timestamp, text: str) -> None:
    with st.form(f"note_form_{note_id}"):
        cols = st.columns([1, 1, 4])
        day = cols[0].date_input("Datum", value=when.date(), format="DD-MM-YYYY", key=f"note_day_{note_id}")
        moment = cols[1].time_input(
            "Tijd", value=when.time().replace(second=0, microsecond=0), step=60, key=f"note_time_{note_id}"
        )
        new_text = cols[2].text_input("Notitie", value=text, key=f"note_text_{note_id}")
        buttons = st.columns([1, 1, 6])
        save = buttons[0].form_submit_button("Opslaan", type="primary")
        cancel = buttons[1].form_submit_button("Annuleren")
    if save and new_text.strip():
        data.store.update_note(note_id, _ts(day, moment), new_text)
    if save or cancel:
        st.session_state.pop("note_editing", None)
        for key in (f"note_day_{note_id}", f"note_time_{note_id}", f"note_text_{note_id}"):
            st.session_state.pop(key, None)
        st.rerun()


def _now() -> pd.Timestamp:
    return pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())


def _ts(day: dt.date, moment: dt.time) -> int:
    return int(pd.Timestamp(dt.datetime.combine(day, moment)).tz_localize(c.tz()).timestamp())

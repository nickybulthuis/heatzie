"""Stooklijn: the heating curve the pump actually applies, from history.

Plots calculated and actual supply temperature against outdoor temperature.
The pump's curve settings are shown when the profile has registers for them
(roles heating_curve, heating_offset, supply_min, supply_max); add them from
the register export. HeatZIE does not draw NIBE's theoretical curves and does
not change settings: it is read-only.
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

PRIO_HEAT = 30  # NIBE priority value for heating
SETTINGS = ("heating_curve", "heating_offset", "supply_min", "supply_max")
# NIBE's own curve (heating curve 0): the supply temperature at seven outdoor temperatures, P1 at -30 °C to P7 at +30.
OWN_CURVE = tuple((f"own_curve_p{n}", outdoor) for n, outdoor in zip(range(1, 8), range(-30, 31, 10), strict=True))
OWN_CURVE_NUMBER = 0


def own_curve(data: c.Data) -> pd.Series | None:
    """The points of the own curve, by outdoor temperature, when that curve is the one in use."""
    if data.value("heating_curve") != OWN_CURVE_NUMBER:
        return None
    points = {outdoor: data.value(role) for role, outdoor in OWN_CURVE}
    points = {x: y for x, y in points.items() if y is not None}
    return pd.Series(points).sort_index() if len(points) >= 2 else None


def auto_mode_text(data: c.Data) -> str | None:
    start, aux = data.value("auto_heating_start"), data.value("auto_aux_stop")
    parts = []
    if start is not None:
        parts.append(f"de pomp verwarmt pas onder {c.nl(start, 0)} °C buiten")
    if aux is not None:
        parts.append(f"de bijverwarming mag alleen onder {c.nl(aux, 0)} °C bijspringen")
    return ("Automodus: " + " en ".join(parts) + ".") if parts else None


def render() -> None:
    st.header("Stooklijn")
    intro(
        "De stooklijn is de belangrijkste instelling voor comfort en verbruik: hij bepaalt hoe warm het "
        "verwarmingswater wordt bij elke buitentemperatuur. Hier zie je de lijn zoals de pomp hem in de praktijk "
        "toepast, met de werkelijke aanvoer tijdens verwarmen, zodat je kunt zien of hij hoger staat dan nodig.",
        HELP["heating_curve"]
        + "\n\n"
        + HELP["lift"]
        + " Daarom is de laagste stooklijn waarbij het huis nog warm genoeg wordt meestal de zuinigste.",
    )
    data = c.Data.load()
    if not data.has("outdoor_temp", "supply_target"):
        st.info("Hiervoor zijn buitentemperatuur en berekende aanvoertemperatuur nodig; deze pomp levert ze niet.")
        c.missing_note(data, "outdoor_temp", "supply_target")
        return
    _, since, _, _ = c.period_picker("curve_period", ["7 dagen", "30 dagen", "1 jaar"], "30 dagen")

    settings_tiles(data)
    curve_changes(data, since)
    df, heating_known = load(data, since // 300 * 300)  # rounded so the cache can hit
    if df.empty or df["outdoor_temp"].dropna().empty:
        st.info("Nog geen gegevens in deze periode.")
        return

    curve = a.curve_by_outdoor(df, "outdoor_temp", ["supply_target", "supply_heating", "room_temp"])
    hours = df.groupby((df["outdoor_temp"] / 1.0).round())["_hours"].sum()
    c.show(chart(df, curve, data))
    if (text := auto_mode_text(data)) is not None:
        st.caption(text + " De stippellijnen in de grafiek tonen die grenzen.")
    st.caption(
        "Elk puntje is een meting; de zwarte lijn is de mediaan van de berekende aanvoer per graad buiten, de "
        "stippellijn de werkelijke aanvoer. De ster is nu. Kouder buiten staat rechts."
    )
    if not heating_known:
        st.caption("Prioriteit is niet beschikbaar: de werkelijke aanvoer bevat ook warmwaterladingen.")
    table(curve, hours, data)
    advice(data)
    c.missing_note(data, "supply_temp", "priority", "room_temp", *SETTINGS)


def curve_changes(data: c.Data, since: int) -> None:
    """The curve settings changed in this period: the chart below mixes the old and the new curve then."""
    changes = data.setting_changes(since, SETTINGS)
    if changes.empty:
        return
    from heatzie.ui.pages import link  # late: pages imports the views

    listed = "; ".join(f"{t:%d-%m} {text}" for t, text in changes[["time", "text"]].itertuples(index=False))
    st.caption(f"In deze periode gewijzigd: {listed}. De grafiek toont oude en nieuwe instelling door elkaar.")
    link("wijzigingen", "Voor en na vergelijken", ":material/history:")


def settings_tiles(data: c.Data) -> None:
    cols = st.columns(4)
    avg = data.value("outdoor_temp_avg")
    cols[0].metric(
        data.label("outdoor_temp", "Buiten"),
        data.text("outdoor_temp"),
        delta=None if avg is None else f"gemiddeld {data.text('outdoor_temp_avg')}",
        delta_color="off",
        delta_arrow="off",
        help=HELP["outdoor_temp"]
        + (
            ""
            if avg is None
            else " Daaronder de gemiddelde buitentemperatuur: daarop rekent de pomp de stooklijn, zodat een korte "
            "koude of warme periode de aanvoer niet meteen laat springen."
        ),
    )
    cols[1].metric("Berekende aanvoer", data.text("supply_target"), help=HELP["supply_target"])
    available = [role for role in SETTINGS if data.has(role)]
    if available:
        sub = st.columns(4)
        for col, role in zip(sub, available, strict=False):  # at most four tiles
            col.metric(c.ROLES[role], data.text(role), help=HELP.get(role))
    else:
        cols[2].metric(
            "Stooklijn",
            "–",
            help="Voeg het register toe via Registers → Registerexport pomp, "
            "met de rol heating_curve (en eventueel heating_offset).",
        )
    if data.has("room_temp"):
        cols[3].metric(data.label("room_temp", "Kamer"), data.text("room_temp"), help=HELP["room_temp"])


@st.cache_data(ttl=300, show_spinner="Stooklijn berekenen…")
def load(_data: c.Data, since: int) -> tuple[pd.DataFrame, bool]:
    """Samples in the period with the supply during heating only. Cached 5 minutes; ``_data`` is not hashed."""
    data = _data
    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz())
    df = data.series(["outdoor_temp", "supply_target", "supply_temp", "room_temp"], since)
    if df.empty or "outdoor_temp" not in df:
        return pd.DataFrame(), False
    df = df.dropna(subset=["outdoor_temp"])
    df["_hours"] = a.step_durations(df.index, c.max_gap_s()) / a.HOUR
    heating_known = data.has("priority")
    if "supply_temp" in df:
        if heating_known:
            prio = a.intervals_from_changes(data.changes("priority", since), start, end)
            mask = a.in_spans(df.index, a.where(prio, lambda v: v == PRIO_HEAT))
            df["supply_heating"] = df["supply_temp"].where(mask)
        else:
            df["supply_heating"] = df["supply_temp"]
    return df, heating_known


def chart(df: pd.DataFrame, curve: pd.DataFrame, data: c.Data) -> go.Figure:
    pts = df.sample(min(len(df), 4000), random_state=1) if len(df) > 4000 else df
    fig = go.Figure()
    if "supply_target" in pts:
        fig.add_trace(
            go.Scatter(
                x=pts["outdoor_temp"],
                y=pts["supply_target"],
                mode="markers",
                name="Berekend (meting)",
                marker=dict(color=c.COLORS["target"], size=4, opacity=0.25),
                hoverinfo="skip",
            )
        )
    if "supply_heating" in pts:
        fig.add_trace(
            go.Scatter(
                x=pts["outdoor_temp"],
                y=pts["supply_heating"],
                mode="markers",
                name=data.label("supply_temp", "Aanvoer tijdens verwarmen (meting)"),
                marker=dict(color=c.COLORS["supply"], size=4, opacity=0.2),
                hoverinfo="skip",
            )
        )
    if "supply_target" in curve:
        fig.add_trace(
            go.Scatter(
                x=curve.index,
                y=curve["supply_target"],
                mode="lines+markers",
                name="Stooklijn (berekend, mediaan)",
                line=dict(color="#343a40", width=3),
            )
        )
    if "supply_heating" in curve:
        fig.add_trace(
            go.Scatter(
                x=curve.index,
                y=curve["supply_heating"],
                mode="lines",
                name="Werkelijke aanvoer (mediaan)",
                line=dict(color=c.COLORS["supply"], width=2, dash="dot"),
            )
        )
    now_x, now_y = data.value("outdoor_temp"), data.value("supply_target")
    if now_x is not None and now_y is not None:
        fig.add_trace(
            go.Scatter(
                x=[now_x],
                y=[now_y],
                mode="markers",
                name="Nu",
                marker=dict(symbol="star", size=16, color=c.COLORS["aux"], line=dict(width=1, color="#fff")),
            )
        )
    own = own_curve(data)
    if own is not None and not pts.empty:
        lo, hi = pts["outdoor_temp"].min() - 3, pts["outdoor_temp"].max() + 3
        xs = np.arange(np.floor(lo), np.ceil(hi) + 1)
        fig.add_trace(
            go.Scatter(
                x=xs,
                y=np.interp(xs, own.index, own.to_numpy()),
                mode="lines",
                name="Eigen stooklijn (ingesteld)",
                line=dict(color="#7048e8", width=2, dash="dash"),
            )
        )
    for role, text in (("auto_heating_start", "verwarmen onder"), ("auto_aux_stop", "bijverwarming onder")):
        x = data.value(role)
        if x is not None:
            fig.add_vline(
                x=x,
                line=dict(color="#868e96", dash="dot", width=1),
                annotation_text=f"{text} {c.nl(x, 0)} °C",
                annotation_position="top",
                annotation_font_color="#868e96",
            )
    c.hline(fig, data.value("supply_min"), "min. aanvoer")
    c.hline(fig, data.value("supply_max"), "max. aanvoer")
    fig.update_xaxes(
        title_text=f"{data.label('outdoor_temp', 'buitentemperatuur')} (°C) — kouder naar rechts",
        autorange="reversed",
        zeroline=True,
    )
    fig.update_yaxes(title_text="aanvoertemperatuur (°C)")
    return c.layout(fig, height=480, hovermode="closest")


TABLE_HELP = {
    "Buiten (°C)": "De buitentemperatuur, afgerond op hele graden. Elke rij is één graad.",
    "Berekend (°C)": "De aanvoertemperatuur die de pomp volgens de stooklijn wilde halen: de middelste "
    "waarde (mediaan) van alle metingen bij deze buitentemperatuur.",
    "Werkelijk bij verwarmen (°C)": "De aanvoertemperatuur die de pomp echt haalde: de mediaan van de metingen "
    "terwijl hij het huis verwarmde, dus zonder warmwaterladingen.",
    "Verschil (K)": "Werkelijk min berekend. Negatief: het water bleef kouder dan de stooklijn vraagt.",
    "Kamer (°C)": "De binnentemperatuur van de hoofdkamer bij deze buitentemperatuur (mediaan).",
    "Uren": "Hoeveel uur het in de gekozen periode deze buitentemperatuur was. Weinig uren: het gemiddelde zegt "
    "minder.",
}


def table(curve: pd.DataFrame, hours: pd.Series, data: c.Data) -> None:
    if curve.empty:
        return
    out = pd.DataFrame(index=curve.index)
    out["Buiten (°C)"] = curve.index
    if "supply_target" in curve:
        out["Berekend (°C)"] = curve["supply_target"].round(1)
    if "supply_heating" in curve:
        out["Werkelijk bij verwarmen (°C)"] = curve["supply_heating"].round(1)
        if "supply_target" in curve:
            out["Verschil (K)"] = (curve["supply_heating"] - curve["supply_target"]).round(1)
    if "room_temp" in curve:
        out["Kamer (°C)"] = curve["room_temp"].round(1)
    out["Uren"] = hours.reindex(curve.index).round(1)
    with st.expander("Per graad buitentemperatuur"):
        c.table(out.sort_index(ascending=False), help=TABLE_HELP, hide_index=True, width="stretch")


def advice(data: c.Data) -> None:
    with st.expander("Hoe lees je dit?"):
        st.markdown(
            "- De **zwarte lijn** is wat de pomp bij elke buitentemperatuur als aanvoer berekent: de stooklijn plus "
            "verschuiving, zoals hij werkelijk wordt toegepast.\n"
            "- Een veelgebruikte vuistregel: is het huis **te koud als het vriest** maar goed bij zacht weer, dan is "
            "de lijn te vlak (hoger stooklijnnummer). Is het **overal even te warm of te koud**, dan pas je de "
            "verschuiving aan.\n"
            "- Een lagere aanvoer is meestal zuiniger. Verander één ding tegelijk en kijk een paar dagen naar het "
            "effect, bijvoorbeeld op de Graadminuten- en Energiepagina.\n"
            "- HeatZIE leest alleen: instellingen wijzig je op de pomp zelf."
            + (
                ""
                if data.has("room_temp")
                else "\n- Met een kamertemperatuurregister (rol room_temp) toont deze pagina ook de kamertemperatuur."
            )
        )

"""Energie: electricity per day against outdoor temperature, and running time of compressor and additional heat.

Electricity comes from the external kWh meter (HomeWizard) when there is one,
else from the pump's own power register, labelled as such. With a tariff set,
the page also shows what it cost.
HeatZIE is not a COP tool: without a heat source there is no COP here.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie import daily as daily_mod
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

KWH_DHW, KWH_HEAT = "kWh warm water", "kWh verwarming"
HOURS_DHW, HOURS_HEAT = "Compressor warm water (uur)", "Compressor verwarming (uur)"


def render() -> None:
    st.header("Energie")
    intro(
        "Hoeveel stroom de warmtepomp per dag gebruikt, waarvoor (verwarmen of warm water) en hoe dat samenhangt met "
        "het weer. Zo zie je of een kouder dagje of iets anders de rekening verklaart.",
        "- **Looptijd**: hoeveel uur compressor en bijverwarming (ELK) per dag draaiden. Zonder elektrameting is dat "
        "de beste maat voor het verbruik.\n"
        "- **Energiesignatuur**: kWh per dag tegen de gemiddelde buitentemperatuur. Hoe kouder, hoe meer stroom; de "
        "lijn laat zien hoeveel per graad.\n"
        "- " + HELP["aux_heater"] + "\n- " + HELP["cop"],
    )
    _, since, _, _ = c.period_picker("energy_period", ["7 dagen", "30 dagen", "1 jaar", "alles"], "30 dagen")
    data = c.Data.load()
    daily = per_day(data, since // 300 * 300)  # round so the cache can hit

    if daily.empty:
        st.info("Nog geen gegevens in deze periode.")
        return

    complete = daily.iloc[:-1]  # today is still running
    labels = c.day_labels(daily.index)
    opacity = c.coverage_opacity(daily.get("Dekking"))
    marks = data.marks(since)
    day_label = dict(zip(daily.index, labels, strict=True))

    def on_day(t: pd.Timestamp) -> str | None:
        return day_label.get(t.normalize())

    # Totals, shares and the scatter only use days that were measured (almost) completely.
    if "Dekking" in complete:
        complete = complete[complete["Dekking"] >= daily_mod.COMPLETE]
    col = st.columns(4)
    if "kWh" in daily:
        col[0].metric(
            "kWh gisteren",
            c.nl(daily["kWh"].iloc[-2]) if len(daily) >= 2 else "–",
            help="Elektriciteit die de warmtepomp gisteren gebruikte, voor verwarmen en warm water samen.",
        )
        col[1].metric("kWh vandaag (tot nu)", f"{daily['kWh'].iloc[-1]:.1f}".replace(".", ","))
    if "Compressor (uur)" in daily:
        col[2].metric(
            "Compressor vandaag",
            f"{daily['Compressor (uur)'].iloc[-1]:.1f} uur".replace(".", ","),
            help="Hoeveel uur de compressor vandaag draaide.",
        )
    if "ELK (uur)" in daily:
        col[3].metric(
            "Bijverwarming vandaag",
            f"{daily['ELK (uur)'].iloc[-1]:.1f} uur".replace(".", ","),
            help=HELP["aux_heater"],
        )

    tariff = c.settings().tariff_eur_kwh
    if "kWh" in daily:
        if data.has("meter_energy") or data.has("meter_power"):
            st.caption("Elektra gemeten door de kWh-meter (HomeWizard) in de voeding van de warmtepomp.")
        else:
            reg = data.reg("electric_power")
            note = "" if reg is None or reg.verified else " Het register is nog niet geverifieerd."
            st.caption(
                f"Elektra volgens de warmtepomp zelf (register '{reg.name if reg else ''}'), niet van een kWh-meter."
                f"{note} Met een HomeWizard kWh-meter (Instellingen) wordt het gemeten."
            )
        if KWH_DHW in daily:
            fig = go.Figure()
            fig.add_trace(
                go.Bar(
                    x=labels,
                    y=daily[KWH_HEAT],
                    name="verwarming en overig",
                    marker_color=c.COLORS["power"],
                    marker_opacity=opacity,
                )
            )
            fig.add_trace(
                go.Bar(
                    x=labels, y=daily[KWH_DHW], name="warm water", marker_color=c.COLORS["dhw"], marker_opacity=opacity
                )
            )
            fig.update_yaxes(title_text="kWh")
            c.mark(fig, marks, on_day)
            c.show(c.layout(fig, height=300, title="Elektra per dag", barmode="stack"))
            total = complete[[KWH_HEAT, KWH_DHW]].sum()
            if total.sum() > 0:
                st.caption(
                    f"Warm water nam {total[KWH_DHW] / total.sum() * 100:.0f}% van de elektra in volledige dagen van "
                    "deze periode. Ingedeeld naar de prioriteit van de pomp; ontdooien en sluimerverbruik vallen "
                    "onder verwarming en overig."
                )
        else:
            fig = go.Figure(
                go.Bar(x=labels, y=daily["kWh"], name="kWh", marker_color=c.COLORS["power"], marker_opacity=opacity)
            )
            fig.update_yaxes(title_text="kWh")
            c.mark(fig, marks, on_day)
            c.show(c.layout(fig, height=300, title="Elektra per dag"))
        if tariff and len(complete):
            kwh = complete["kWh"]
            dhw = f", waarvan warm water {c.euro(complete[KWH_DHW].sum() * tariff, 0)}" if KWH_DHW in complete else ""
            st.caption(
                f"Kosten bij {c.euro(tariff, 3)} per kWh: {c.euro(kwh.sum() * tariff, 0)} over {len(kwh)} volledige "
                f"dagen{dhw}, gemiddeld {c.euro(kwh.mean() * tariff)} per dag. Vandaag tot nu: "
                f"{c.euro(daily['kWh'].iloc[-1] * tariff)}."
            )
    else:
        st.info(
            "Geen elektrameting beschikbaar. Hieronder staat de looptijd van compressor en bijverwarming; "
            "kWh per dag verschijnt zodra er een kWh-meter of een vermogensregister is."
        )

    split = HOURS_HEAT in daily
    compressor_cols = [HOURS_HEAT, HOURS_DHW] if split else ["Compressor (uur)"]
    runtime_cols = [col for col in (*compressor_cols, "ELK (uur)") if col in daily]
    if runtime_cols:
        fig = go.Figure()
        colors = {
            "Compressor (uur)": c.COLORS["hz"],
            HOURS_HEAT: c.COLORS["hz"],
            HOURS_DHW: c.COLORS["dhw"],
            "ELK (uur)": c.COLORS["aux"],
        }
        for name in runtime_cols:
            fig.add_trace(
                go.Bar(
                    x=labels,
                    y=daily[name],
                    name=name.replace(" (uur)", ""),
                    marker_color=colors[name],
                    marker_opacity=opacity,
                    # Heating and hot water stack into one compressor bar; ELK stands beside it.
                    offsetgroup="elk" if name == "ELK (uur)" else "compressor",
                )
            )
        if "Starts" in daily:
            fig.add_trace(
                go.Scatter(
                    x=labels,
                    y=daily["Starts"],
                    name="Compressorstarts",
                    yaxis="y2",
                    mode="lines+markers",
                    line=dict(color="#495057"),
                )
            )
        fig.update_yaxes(title_text="uur")
        c.mark(fig, marks, on_day)
        c.show(
            c.layout(
                fig,
                height=320,
                title="Looptijd per dag",
                barmode="relative",
                yaxis2=dict(overlaying="y", side="right", showgrid=False, title="starts", rangemode="tozero"),
            )
        )
        if "ELK (uur)" in daily and "Compressor (uur)" in daily:
            total = complete[["Compressor (uur)", "ELK (uur)"]].sum()
            if total["Compressor (uur)"] > 0:
                share = total["ELK (uur)"] / (total["Compressor (uur)"] + total["ELK (uur)"]) * 100
                st.caption(
                    f"Bijverwarming draaide {share:.0f}% van de looptijd in volledige dagen van deze periode "
                    "(aandeel in tijd, niet in energie)."
                )

    y = "kWh" if "kWh" in complete else ("Compressor (uur)" if "Compressor (uur)" in complete else None)
    if y and "Buiten (°C)" in complete and len(complete) >= 3:
        fig = go.Figure(
            go.Scatter(
                x=complete["Buiten (°C)"],
                y=complete[y],
                mode="markers",
                text=complete.index.strftime("%d-%m"),
                marker=dict(color=c.COLORS["power"] if y == "kWh" else c.COLORS["hz"], size=9),
                hovertemplate="%{text}: %{x:.1f} °C, %{y:.1f}<extra></extra>",
            )
        )
        fit = a.energy_signature(complete["Buiten (°C)"], complete[y])
        if fit is not None:
            slope, at_limit = fit
            xs = [complete["Buiten (°C)"].min(), a.HEATING_SEASON_MAX]
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=[at_limit + slope * (x - a.HEATING_SEASON_MAX) for x in xs],
                    mode="lines",
                    name="lijn door de stookdagen",
                    line=dict(color="#495057", dash="dash"),
                    hoverinfo="skip",
                )
            )
        fig.update_xaxes(title_text="gemiddelde buitentemperatuur (°C)")
        fig.update_yaxes(title_text=y)
        c.show(
            c.layout(fig, height=360, title=f"{y.split(' ')[0]} per dag tegen buitentemperatuur", hovermode="closest")
        )
        st.caption("Elke stip is een volledige dag. Hoe kouder (links), hoe meer verbruik.")
        if fit is not None:
            unit = "kWh" if y == "kWh" else "uur"
            st.caption(
                f"Energiesignatuur: elke graad kouder kost ongeveer {c.nl(-slope, 2)} {unit} per dag extra"
                + (f" (gemiddeld {c.nl(-slope * 1000 / 24, 0)} W)" if y == "kWh" else "")
                + f". Bij {c.nl(a.HEATING_SEASON_MAX, 0)} °C, waar het stoken ophoudt, blijft {c.nl(at_limit)} {unit} "
                "per dag over: warm water en sluimerverbruik. Dagen ver boven de lijn waren duurder dan het weer "
                "verklaart; ligt de lijn na een wijziging lager, dan loopt de installatie zuiniger."
            )
    c.coverage_note(daily.get("Dekking"))
    c.missing_note(
        data, "electric_power", "compressor_hz", "priority", "aux_heater", "compressor_starts", "outdoor_temp"
    )


# Day summary key -> column on this page.
COLUMNS = {
    "kwh": "kWh",
    "kwh_dhw": KWH_DHW,
    "compressor_h": "Compressor (uur)",
    "compressor_dhw_h": HOURS_DHW,
    "aux_h": "ELK (uur)",
    "starts": "Starts",
    "outdoor_mean": "Buiten (°C)",
    "coverage": "Dekking",
}


@st.cache_data(ttl=300, show_spinner="Gegevens per dag berekenen…")
def per_day(_data: c.Data, since: int) -> pd.DataFrame:
    """One row per local day, from the day summaries. Cached for 5 minutes; the hash ignores ``_data``."""
    days = _data.daily(since)
    daily = days[list(COLUMNS)].rename(columns=COLUMNS).dropna(axis=1, how="all")
    if daily.empty or set(daily.columns) <= {"Dekking"}:
        return pd.DataFrame()
    # Every day from the first day with data until today; runtime 0 on days without running.
    end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(c.tz()).normalize()
    all_days = pd.date_range(daily.index.min(), end, freq="D")
    fill = {k: 0.0 for k in ("Compressor (uur)", "ELK (uur)", HOURS_DHW, KWH_DHW, "Dekking") if k in daily}
    daily = daily.reindex(all_days).fillna(fill)
    if KWH_DHW in daily:
        daily[KWH_HEAT] = (daily["kWh"] - daily[KWH_DHW]).clip(lower=0)
    if HOURS_DHW in daily and "Compressor (uur)" in daily:
        daily[HOURS_HEAT] = (daily["Compressor (uur)"] - daily[HOURS_DHW]).clip(lower=0)
    return daily

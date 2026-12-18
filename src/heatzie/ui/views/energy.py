"""Energie: electricity per day against outdoor temperature, and running time of compressor and additional heat.

Electricity comes from the external kWh meter (HomeWizard) when there is one,
else from the pump's own power register, labelled as such. With a tariff set,
the page also shows what it cost.
HeatZIE is not a COP tool and measures no heat. When the pump keeps an energy log (heat produced and electricity
used per hour, both its own estimates), the page shows the ratio as an estimated COP, always labelled as such;
without a heat source there is no COP here.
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
HEAT, HEAT_DHW = "Warmte (schatting pomp)", "Warmte warm water (schatting pomp)"
LOG_KWH, LOG_KWH_DHW = "Elektra (energielog)", "Elektra warm water (energielog)"
LOG_AUX, LOG_AUX_DHW = "Bijverwarming (energielog)", "Bijverwarming warm water (energielog)"
MIN_COP_KWH = 0.5  # a day with less electricity than this gets no COP of its own: too little to divide by
MIN_HOUR_KWH = 0.1  # the same for a single hour (Nu)


def render() -> None:
    st.header("Energie")
    intro(
        "Hoeveel stroom de warmtepomp per dag gebruikt, waarvoor (verwarmen of warm water) en hoe dat samenhangt met "
        "het weer. Zo zie je of een kouder dagje of iets anders de rekening verklaart.",
        "- **Looptijd**: hoeveel uur compressor en bijverwarming (ELK) per dag draaiden. Zonder elektrameting is dat "
        "de beste maat voor het verbruik.\n"
        "- **Energiesignatuur**: kWh per dag tegen de gemiddelde buitentemperatuur. Hoe kouder, hoe meer stroom; de "
        "lijn laat zien hoeveel per graad.\n"
        "- "
        + HELP["aux_heater"]
        + "\n- **Geschatte COP** (als de pomp een energielog bijhoudt): "
        + HELP["estimated_cop"],
    )
    choice, since, _, _ = c.period_picker("energy_period", ["7 dagen", "30 dagen", "1 jaar", "alles"], "30 dagen")
    data = c.Data.load()
    daily = per_day(data, since // 300 * 300)  # round so the cache can hit

    if daily.empty:
        st.info("Nog geen gegevens in deze periode.")
        return

    complete = daily.iloc[:-1]  # today is still running
    labels = c.day_labels(daily.index)
    opacity = c.coverage_opacity(daily.get("Dekking"))
    marks = data.marks(since)
    on_day = c.on_days(daily.index, labels)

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
    total_aux = data.value("aux_hours")
    if "ELK (uur)" in daily:
        col[3].metric(
            "Bijverwarming vandaag",
            f"{daily['ELK (uur)'].iloc[-1]:.1f} uur".replace(".", ","),
            delta=None if total_aux is None else f"totaal {c.nl(total_aux, 0)} uur",
            delta_color="off",
            delta_arrow="off",
            help=HELP["aux_heater"]
            + ("" if total_aux is None else " Daaronder de bedrijfsuren van de bijverwarming sinds de installatie."),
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

    lifetime(data, shown=_estimated_cop(daily, complete, labels, opacity, marks, on_day))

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
                name="volledige dagen",
                text=complete.index.strftime("%d-%m"),
                marker=dict(color=c.COLORS["power"] if y == "kWh" else c.COLORS["hz"], size=9),
                hovertemplate="%{text}: %{x:.1f} °C, %{y:.1f}<extra></extra>",
            )
        )
        fit = a.energy_signature(complete["Buiten (°C)"], complete[y])
        before = previous_period(data, choice, since, daily.index.min())
        before_fit = (
            a.energy_signature(before["Buiten (°C)"], before[y]) if y in before and "Buiten (°C)" in before else None
        )
        lines = [(fit, "lijn door de stookdagen", "#495057"), (before_fit, PREVIOUS_LINE, "#adb5bd")]
        for line, name, color in lines:
            if line is None:
                continue
            slope, at_limit = line
            xs = [complete["Buiten (°C)"].min(), a.HEATING_SEASON_MAX]
            fig.add_trace(
                go.Scatter(
                    x=xs,
                    y=[at_limit + slope * (x - a.HEATING_SEASON_MAX) for x in xs],
                    mode="lines",
                    name=name,
                    line=dict(color=color, dash="dash" if color == "#495057" else "dot"),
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
        if before_fit is not None:
            back = {v: k for k, v in COLUMNS.items()}
            key = back[y]
            c.weather_metric(
                a.weather_expected(before.rename(columns=back), complete.rename(columns=back), key),
                key,
                "in de periode ervoor (de grijze stippellijn)",
            )
    c.coverage_note(daily.get("Dekking"))
    c.missing_note(
        data, "electric_power", "compressor_hz", "priority", "aux_heater", "compressor_starts", "outdoor_temp"
    )


# Day summary key -> column on this page.
PREVIOUS_LINE = "lijn van de periode ervoor"


def previous_period(data: c.Data, choice: str, since: int, first: pd.Timestamp) -> pd.DataFrame:
    """The complete days of the period just before the chosen one, as long as it ("alles" has none)."""
    if choice == "alles":
        return pd.DataFrame()
    length = c.PERIODS[choice]
    days = per_day(data, (since - length) // 300 * 300)
    if days.empty:
        return days
    days = days[days.index < first]
    return days[days["Dekking"] >= daily_mod.COMPLETE] if "Dekking" in days else days


COLUMNS = {
    "kwh": "kWh",
    "kwh_dhw": KWH_DHW,
    "compressor_h": "Compressor (uur)",
    "compressor_dhw_h": HOURS_DHW,
    "aux_h": "ELK (uur)",
    "starts": "Starts",
    "outdoor_mean": "Buiten (°C)",
    "log_heat_kwh": HEAT,
    "log_heat_kwh_dhw": HEAT_DHW,
    "log_kwh": LOG_KWH,
    "log_kwh_dhw": LOG_KWH_DHW,
    "log_aux_kwh": LOG_AUX,
    "log_aux_kwh_dhw": LOG_AUX_DHW,
    "coverage": "Dekking",
}


def cop(heat: pd.Series | float, used: pd.Series | float, min_kwh: float = MIN_COP_KWH):
    """Heat produced per kWh of electricity, both from the pump's energy log; empty when too little was used."""
    if isinstance(used, pd.Series):
        return (heat / used).where(used >= min_kwh)
    return heat / used if used >= min_kwh else None


def last_hour(data: c.Data) -> tuple[float, float] | None:
    """Heat produced and electricity used (compressor plus additional heat) in the last hour, from the energy log.

    None when the pump keeps no energy log or a part of it has no value yet."""
    heat_roles = ("heat_produced_heating", "heat_produced_dhw")
    used_roles = ("energy_used_heating", "energy_used_dhw")
    if not data.has(*heat_roles, *used_roles):
        return None
    values = [data.value(r) for r in (*heat_roles, *used_roles)]
    if any(v is None for v in values):
        return None
    aux = sum(data.value(r) or 0.0 for r in ("aux_energy_heating", "aux_energy_dhw") if data.has(r))
    return values[0] + values[1], values[2] + values[3] + aux


def today_cop(data: c.Data) -> float | None:
    """Estimated COP of today so far, from the day summary (cached like the Energie page)."""
    midnight = int(pd.Timestamp.now(tz=c.tz()).normalize().timestamp())
    days = per_day(data, midnight)
    if days.empty or HEAT not in days or LOG_KWH not in days:
        return None
    today = days.iloc[[-1]].dropna(subset=[HEAT, LOG_KWH])
    if today.empty:
        return None
    return cop(float(today[HEAT].iloc[0]), float(electricity(today).iloc[0]))


def electricity(days: pd.DataFrame, dhw: bool = False) -> pd.Series:
    """Electricity in the energy log: compressor plus additional heat (logged separately by the pump).

    ``dhw`` gives the part for hot water only."""
    kwh, aux = (LOG_KWH_DHW, LOG_AUX_DHW) if dhw else (LOG_KWH, LOG_AUX)
    return days[kwh] + (days[aux].fillna(0) if aux in days else 0)


def lifetime(data: c.Data, shown: bool) -> None:
    """Heat and electricity since installation from the pump's own running totals, and their ratio. An estimate:
    both come from the pump, there is no heat meter."""
    heat, used = data.value("heat_produced_total"), data.value("electricity_used_total")
    if heat is None or used is None:
        return
    if not shown:
        st.subheader("Geschatte COP")
    ratio = cop(heat, used)
    col = st.columns(4)
    col[0].metric(
        "Geschatte COP, sinds installatie",
        c.nl(ratio, 1) if ratio else "–",
        help=HELP["estimated_cop"] + " Hier uit de totalen die de pomp sinds de installatie bijhoudt.",
    )
    col[1].metric(c.ROLES["heat_produced_total"], f"{c.nl(heat, 0)} kWh")
    col[2].metric(c.ROLES["electricity_used_total"], f"{c.nl(used, 0)} kWh")
    st.caption(
        "Een schatting, geen meting: warmte en elektra zijn de totalen van de pomp zelf (Tot. productie en Tot. "
        "verbruik). Met een eigen kWh-meter kun je de elektra van de pomp naast de meter leggen."
    )


def _estimated_cop(daily, complete, labels, opacity, marks, on_day) -> bool:
    """Heat produced against electricity used, per day, from the pump's own energy log. Always an estimate.
    Whether the section was shown."""
    if HEAT not in daily or LOG_KWH not in daily or daily[HEAT].isna().all():
        return False
    st.subheader("Geschatte COP")
    used = electricity(daily)
    per_day = cop(daily[HEAT], used)
    col = st.columns(4)
    if len(complete) and HEAT in complete:
        done = complete.dropna(subset=[HEAT, LOG_KWH])
        total = cop(done[HEAT].sum(), electricity(done).sum())
        col[0].metric("Geschatte COP, periode", c.nl(total, 1) if total else "–", help=HELP["estimated_cop"])
        if HEAT_DHW in done and LOG_KWH_DHW in done:
            all_kwh, dhw_kwh = electricity(done).sum(), electricity(done, dhw=True).sum()
            heat = cop(done[HEAT].sum() - done[HEAT_DHW].sum(), all_kwh - dhw_kwh)
            dhw = cop(done[HEAT_DHW].sum(), dhw_kwh)
            col[1].metric("Verwarming", c.nl(heat, 1) if heat else "–")
            col[2].metric("Warm water", c.nl(dhw, 1) if dhw else "–")
        col[3].metric("Warmte, periode", f"{c.nl(done[HEAT].sum(), 0)} kWh")

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=labels, y=daily[HEAT], name="warmte (schatting)", marker_color=c.COLORS["supply"], marker_opacity=opacity
        )
    )
    fig.add_trace(go.Bar(x=labels, y=used, name="elektra", marker_color=c.COLORS["power"], marker_opacity=opacity))
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=per_day,
            name="geschatte COP",
            yaxis="y2",
            mode="lines+markers",
            line=dict(color="#495057"),
            hovertemplate="%{y:.1f}<extra>geschatte COP</extra>",
        )
    )
    fig.update_yaxes(title_text="kWh")
    c.mark(fig, marks, on_day)
    c.show(
        c.layout(
            fig,
            height=320,
            title="Warmte en elektra per dag volgens de pomp",
            barmode="group",
            yaxis2=dict(
                overlaying="y", side="right", showgrid=False, title="COP (schatting)", rangemode="tozero", dtick=1
            ),
        )
    )
    st.caption(
        "Een schatting, geen meting: zowel de warmte als de elektra komen uit het energielog dat de pomp zelf "
        "bijhoudt, er zit geen warmtemeter in de installatie. Elektra is compressor plus bijverwarming; de pomp "
        "documenteert niet precies wat ze meetelt. Gebruik het om dagen en instellingen met elkaar te vergelijken, "
        f"niet als absoluut rendement. Dagen met minder dan {c.nl(MIN_COP_KWH, 1)} kWh krijgen geen eigen COP."
    )

    days = complete.dropna(subset=[HEAT, LOG_KWH]) if HEAT in complete else complete.iloc[0:0]
    if "Buiten (°C)" in days and len(days) >= 3:
        days = days.assign(cop=cop(days[HEAT], electricity(days))).dropna(subset=["cop", "Buiten (°C)"])
        if len(days) >= 3:
            fig = go.Figure(
                go.Scatter(
                    x=days["Buiten (°C)"],
                    y=days["cop"],
                    mode="markers",
                    text=days.index.strftime("%d-%m"),
                    marker=dict(color=c.COLORS["supply"], size=9),
                    hovertemplate="%{text}: %{x:.1f} °C, COP %{y:.1f}<extra></extra>",
                )
            )
            fig.update_xaxes(title_text="gemiddelde buitentemperatuur (°C)")
            fig.update_yaxes(title_text="geschatte COP", rangemode="tozero")
            c.show(
                c.layout(fig, height=320, title="Geschatte COP per dag tegen buitentemperatuur", hovermode="closest")
            )
            st.caption(
                "Kouder buiten betekent meer verschil tussen buitenlucht en aanvoer, dus een lagere COP. Een dag ver "
                "onder de andere bij dezelfde temperatuur: kijk naar bijverwarming, ontdooien of veel warm water."
            )
    return True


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

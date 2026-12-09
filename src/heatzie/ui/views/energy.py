"""Energie: electricity per day against outdoor temperature, and running time of compressor and additional heat.

There is no external kWh meter yet (phase 4). Electricity comes from the
pump's own power register when it has one, and is labelled as such.
HeatZIE is not a COP tool: without a heat source there is no COP here.
"""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie import events as ev
from heatzie.ui import common as c

KWH_DHW, KWH_HEAT = "kWh warm water", "kWh verwarming"
HOURS_DHW, HOURS_HEAT = "Compressor warm water (uur)", "Compressor verwarming (uur)"


def render() -> None:
    st.header("Energie")
    _, since, _, _ = c.period_picker("energy_period", ["7 dagen", "30 dagen", "1 jaar"], "30 dagen")
    data = c.Data.load()
    daily = per_day(data, since // 300 * 300)  # round so the cache can hit

    if daily.empty:
        st.info("Nog geen gegevens in deze periode.")
        return

    complete = daily.iloc[:-1]  # today is still running
    labels = c.day_labels(daily.index)
    col = st.columns(4)
    if "kWh" in daily:
        col[0].metric("kWh gisteren", f"{complete['kWh'].iloc[-1]:.1f}".replace(".", ",") if len(complete) else "–")
        col[1].metric("kWh vandaag (tot nu)", f"{daily['kWh'].iloc[-1]:.1f}".replace(".", ","))
    if "Compressor (uur)" in daily:
        col[2].metric("Compressor vandaag", f"{daily['Compressor (uur)'].iloc[-1]:.1f} uur".replace(".", ","))
    if "ELK (uur)" in daily:
        col[3].metric("Bijverwarming vandaag", f"{daily['ELK (uur)'].iloc[-1]:.1f} uur".replace(".", ","))

    if "kWh" in daily:
        reg = data.reg("electric_power")
        note = "" if reg is None or reg.verified else " Het register is nog niet geverifieerd."
        st.caption(
            f"Elektra volgens de warmtepomp zelf (register '{reg.name if reg else ''}'), niet van een kWh-meter.{note} "
            "Een externe kWh-meter (P1, Shelly, Modbus) komt in een latere versie."
        )
        if KWH_DHW in daily:
            fig = go.Figure()
            fig.add_trace(
                go.Bar(x=labels, y=daily[KWH_HEAT], name="verwarming en overig", marker_color=c.COLORS["power"])
            )
            fig.add_trace(go.Bar(x=labels, y=daily[KWH_DHW], name="warm water", marker_color=c.COLORS["dhw"]))
            fig.update_yaxes(title_text="kWh")
            c.show(c.layout(fig, height=300, title="Elektra per dag", barmode="stack"))
            total = complete[[KWH_HEAT, KWH_DHW]].sum()
            if total.sum() > 0:
                st.caption(
                    f"Warm water nam {total[KWH_DHW] / total.sum() * 100:.0f}% van de elektra in volledige dagen van "
                    "deze periode. Ingedeeld naar de prioriteit van de pomp; ontdooien en sluimerverbruik vallen "
                    "onder verwarming en overig."
                )
        else:
            fig = go.Figure(go.Bar(x=labels, y=daily["kWh"], name="kWh", marker_color=c.COLORS["power"]))
            fig.update_yaxes(title_text="kWh")
            c.show(c.layout(fig, height=300, title="Elektra per dag"))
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
        fig.update_xaxes(title_text="gemiddelde buitentemperatuur (°C)")
        fig.update_yaxes(title_text=y)
        c.show(
            c.layout(fig, height=360, title=f"{y.split(' ')[0]} per dag tegen buitentemperatuur", hovermode="closest")
        )
    c.missing_note(
        data, "electric_power", "compressor_hz", "priority", "aux_heater", "compressor_starts", "outdoor_temp"
    )


@st.cache_data(ttl=300, show_spinner="Gegevens per dag berekenen…")
def per_day(_data: c.Data, since: int) -> pd.DataFrame:
    """One row per local day. Cached for 5 minutes; the hash ignores ``_data``."""
    data = _data
    now = time.time()
    start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(c.tz())
    gap = c.max_gap_s()
    columns: dict[str, pd.Series] = {}

    df = data.series(
        ["electric_power", "compressor_hz", "outdoor_temp", "compressor_starts", "compressor_hours_dhw"], since
    )
    hw = None
    if data.has("priority"):
        hw = ev.state_spans(data.changes("priority", since), start, end, lambda v: v == ev.PRIO_HOT_WATER)
    if "electric_power" in df:
        columns["kWh"] = a.kwh_per_day(df["electric_power"], gap)
        if hw is not None:
            power = df["electric_power"].dropna()
            kwh = a.energy_kwh(power, gap)[a.in_spans(power.index, hw)]
            columns[KWH_DHW] = kwh.groupby(kwh.index.normalize()).sum()
    if "compressor_hz" in df:
        hz = df["compressor_hz"].dropna()
        steps = a.step_durations(hz.index, gap)
        running = steps[hz > 0]
        columns["Compressor (uur)"] = running.groupby(running.index.normalize()).sum() / a.HOUR
        if hw is not None:
            dhw = steps[(hz > 0) & a.in_spans(hz.index, hw)]
            columns[HOURS_DHW] = dhw.groupby(dhw.index.normalize()).sum() / a.HOUR
    if HOURS_DHW not in columns and "compressor_hours_dhw" in df:
        # Without a priority log: the pump's own counter (whole hours, so coarse per day).
        columns[HOURS_DHW] = a.counter_per_day(df["compressor_hours_dhw"])
    if "outdoor_temp" in df:
        columns["Buiten (°C)"] = a.daily_mean(df["outdoor_temp"])
    if "compressor_starts" in df:
        columns["Starts"] = a.counter_per_day(df["compressor_starts"])
    if data.has("aux_heater"):
        aux = a.intervals_from_changes(data.changes("aux_heater", since), start, end)
        columns["ELK (uur)"] = a.hours_per_day(a.where(aux, lambda v: v > 0))

    if not columns:
        return pd.DataFrame()
    daily = pd.DataFrame(columns)
    if daily.dropna(how="all").empty:
        return pd.DataFrame()
    # Every day from the first day with data until today; runtime 0 on days without running.
    days = pd.date_range(daily.dropna(how="all").index.min(), end.normalize(), freq="D")
    fill = {k: 0.0 for k in ("Compressor (uur)", "ELK (uur)", HOURS_DHW, KWH_DHW) if k in daily}
    daily = daily.reindex(days).fillna(fill)
    if KWH_DHW in daily:
        daily[KWH_HEAT] = (daily["kWh"] - daily[KWH_DHW]).clip(lower=0)
    if HOURS_DHW in daily and "Compressor (uur)" in daily:
        daily[HOURS_HEAT] = (daily["Compressor (uur)"] - daily[HOURS_DHW]).clip(lower=0)
    return daily

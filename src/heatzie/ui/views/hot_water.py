"""Boiler: hot water temperature against start/stop, charges per day and additional heat used for it."""

from __future__ import annotations

import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis as a
from heatzie import events as ev
from heatzie.profiles.roles import SETTING_ROLES
from heatzie.ui import common as c
from heatzie.ui.glossary import HELP, intro

PRIO_HOT_WATER = ev.PRIO_HOT_WATER
STOP_MARGIN_K = 0.5  # a charge reached its stop temperature when it came this close
WH_PER_LITRE_K = 1.163  # heat to warm one litre of water by one kelvin
PERIODIC_MARGIN_K = 1.0  # a charge that came this close to the periodic increase stop temperature was one
DHW_SETTINGS = tuple(r for r in SETTING_ROLES if r.startswith("dhw_"))
MODE_SUFFIX = {0: "low", 1: "normal", 2: "high"}  # hot water mode -> start/stop role suffix


def render() -> None:
    st.header("Boiler")
    intro(
        "De boiler is de voorraad warm water. Hier zie je wanneer de pomp hem oplaadt, hoe lang dat duurt, wat het "
        "kost "
        "en hoeveel warmte de boiler tussendoor verliest. Zo zie je of de warmwaterstand bij je verbruik past.",
        HELP["dhw_charge"]
        + " Tijdens een lading verwarmt de pomp het huis niet: hij doet één ding tegelijk.\n\n"
        + HELP["dhw_periodic"],
    )
    data = c.Data.load()
    if not data.has("dhw_top") and not data.has("dhw_charge"):
        st.info("Deze pomp levert geen boilertemperatuur.")
        return
    _, since, _, _ = c.period_picker("dhw_period", ["24 uur", "7 dagen", "30 dagen"], "24 uur")
    live(since)


def thresholds(data: c.Data) -> tuple[float | None, float | None, str]:
    mode = data.value("dhw_mode")
    suffix = MODE_SUFFIX.get(int(mode), "normal") if mode is not None else "normal"
    return data.value(f"dhw_start_{suffix}"), data.value(f"dhw_stop_{suffix}"), data.text("dhw_mode")


@st.fragment(run_every=c.refresh_s())
def live(since: int) -> None:
    data = c.Data.load()
    now = time.time()
    start_ts = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(c.tz())
    end_ts = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(c.tz())
    start_t, stop_t, mode_text = thresholds(data)

    hw_spans = aux_hw = pd.DataFrame(columns=["start", "end"])
    if data.has("priority"):
        prio = a.intervals_from_changes(data.changes("priority", since), start_ts, end_ts)
        hw_spans = a.where(prio, lambda v: v == PRIO_HOT_WATER)
        if data.has("aux_heater"):
            aux = a.intervals_from_changes(data.changes("aux_heater", since), start_ts, end_ts)
            aux_hw = a.intersect(hw_spans, a.where(aux, lambda v: v > 0))

    today = end_ts.normalize()
    charges_today = int(((hw_spans["start"] >= today) if not hw_spans.empty else pd.Series(dtype=bool)).sum())
    aux_today = a.hours_per_day(aux_hw)
    aux_today_min = float(aux_today.get(today, 0.0)) * 60

    col = st.columns(4)
    col[0].metric(data.label("dhw_top", "Boiler boven"), data.text("dhw_top"), help=HELP["dhw_top"])
    col[1].metric(data.label("dhw_charge", "Laadtemperatuur"), data.text("dhw_charge"), help=HELP["dhw_charge_temp"])
    col[2].metric(
        "Stand",
        mode_text,
        help=HELP["dhw_mode"]
        + ("" if start_t is None else f" Nu: start {start_t:.1f} °C, stop {stop_t:.1f} °C.".replace(".", ",")),
    )
    if data.has("priority"):
        col[3].metric(
            "Ladingen vandaag",
            charges_today,
            delta=f"ELK {aux_today_min:.0f} min" if data.has("aux_heater") else None,
            delta_color="off",
            delta_arrow="off",
            help=HELP["dhw_charge"] + " Daaronder hoeveel minuten de bijverwarming (ELK) vandaag meehielp.",
        )

    if data.value("dhw_more"):
        st.info("**Meer warm water** staat aan: de pomp maakt tijdelijk extra warm water, heter dan de gekozen stand.")
    df = data.series(["dhw_top", "dhw_charge"], since)
    if df.empty:
        st.info("Nog geen gegevens in deze periode.")
        return
    df = a.thin(df)
    fig = go.Figure()
    if "dhw_top" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["dhw_top"],
                name=data.label("dhw_top", "Boiler boven"),
                line=dict(color=c.COLORS["dhw"], width=2),
            )
        )
    if "dhw_charge" in df:
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["dhw_charge"],
                name=data.label("dhw_charge", "Laadtemperatuur"),
                line=dict(color=c.COLORS["dhw2"]),
            )
        )
    c.hline(fig, start_t, f"start ({mode_text})", c.COLORS["return"])
    c.hline(fig, stop_t, f"stop ({mode_text})", c.COLORS["supply"])
    c.shade(fig, hw_spans.tail(200), c.COLORS["dhw"], "warm water")
    c.shade(fig, aux_hw.tail(200), c.COLORS["aux"], "ELK tijdens warm water", opacity=0.35)
    fig.update_yaxes(title_text="°C")
    c.mark(fig, data.marks(since, DHW_SETTINGS))
    c.show(c.layout(fig, height=420))
    st.caption(
        "De temperaturen in de boiler met de start- en stoptemperatuur van de huidige stand. Roze vlakken zijn "
        "ladingen, rode vlakken ladingen waarbij de bijverwarming (ELK) meehielp."
    )

    if data.has("priority") and not hw_spans.empty:
        per_day = pd.DataFrame(
            {
                "Ladingen": hw_spans.groupby(hw_spans["start"].dt.normalize()).size(),
                "ELK (min)": a.hours_per_day(aux_hw) * 60,
            }
        ).fillna(0)
        if len(per_day) > 1:
            days = c.day_labels(per_day.index)
            marks, on_day = data.marks(since, DHW_SETTINGS), c.on_days(per_day.index)
            left, right = st.columns(2)
            with left:
                fig = go.Figure(go.Bar(x=days, y=per_day["Ladingen"], marker_color=c.COLORS["dhw"]))
                fig.update_yaxes(title_text="ladingen", dtick=1)
                c.mark(fig, marks, on_day)
                c.show(c.layout(fig, height=280, title="Ladingen per dag"))
            if data.has("aux_heater"):
                with right:
                    fig = go.Figure(go.Bar(x=days, y=per_day["ELK (min)"], marker_color=c.COLORS["aux"]))
                    fig.update_yaxes(title_text="minuten", rangemode="tozero")
                    c.mark(fig, marks, on_day)
                    c.show(c.layout(fig, height=280, title="ELK tijdens warm water per dag"))
    charges(data, since, stop_t)
    if data.has("priority"):
        cooling(data, since, hw_spans)
    c.missing_note(data, "dhw_top", "dhw_charge", "dhw_mode", "priority", "aux_heater", "electric_power")


CHARGE_HELP = {
    "Start": "Wanneer de warmwaterlading begon.",
    "Duur (min)": "Hoe lang de pomp warm water maakte, in minuten.",
    "Laad voor (°C)": "Laadtemperatuur (BT6) bij de eerste meting van de lading. De pomp start een lading als deze "
    "voeler onder de starttemperatuur zakt.",
    "Laad na (°C)": "Laadtemperatuur (BT6) bij de laatste meting van de lading. De pomp stopt als deze voeler de "
    "stoptemperatuur haalt.",
    "Opwarming (K)": "Hoeveel graden de laadtemperatuur steeg: na min voor.",
    "Laad max (°C)": "De hoogste laadtemperatuur tijdens de lading.",
    "Boven na (°C)": "Temperatuur bovenin de boiler (BT7) aan het eind van de lading: het warmste water, dat je als "
    "eerste tapt. Die zit in de warme bovenlaag en beweegt tijdens een lading nauwelijks.",
    "Max Hz": "Het hoogste toerental van de compressor tijdens de lading.",
    "kWh": "Elektriciteit die de lading kostte, opgeteld uit het vermogen (van de kWh-meter of zoals de pomp het "
    "zelf berekent). Leeg: tijdens de lading is geen vermogen gemeten.",
    "ELK (min)": "Minuten dat de elektrische bijverwarming meehielp. Zulke ladingen kosten veel meer stroom.",
    "Stop gehaald": "Of de laadtemperatuur (bijna) de huidige stoptemperatuur haalde. Nee: de lading stopte "
    "eerder, bijvoorbeeld door SG Ready of verwarmingsvraag.",
    "Periodiek": "Of dit een periodieke verhoging was (legionellabescherming): die gaat heter en kost meer.",
}


def charges(data: c.Data, since: int, stop_t: float | None) -> None:
    """One row per hot water charge: how far, how long, how much electricity, and whether the ELK helped."""
    if not data.has("priority"):
        return
    df = data.events(ev.DHW_CHARGE, since)
    if df.empty:
        return
    st.subheader("Ladingen")
    df = df.assign(rise=df["charge_end"] - df["charge_start"])
    # A charge stored without power readings may hold 0 kWh instead of nothing: a charge never costs nothing.
    df["kwh"] = df["kwh"].where(df["kwh"] > 0)
    has_kwh = df["kwh"].notna().any() and (data.has("electric_power") or data.has("meter_power"))
    tariff = c.settings().tariff_eur_kwh
    col = st.columns(4)
    col[0].metric(
        "Gemiddelde duur",
        f"{c.nl(df['minutes'].mean(), 0)} min",
        help="Gemiddelde duur van een lading over de gekozen periode.",
    )
    col[1].metric(
        "Gemiddelde opwarming",
        f"{c.nl(df['rise'].mean())} K",
        help="Hoeveel graden de laadtemperatuur (BT6) gemiddeld steeg per lading.",
    )
    if has_kwh:
        col[2].metric(
            "Gemiddeld per lading",
            f"{c.nl(df['kwh'].mean(), 2)} kWh",
            delta=c.euro(df["kwh"].mean() * tariff) if tariff else None,
            delta_color="off",
            delta_arrow="off",
            help="Elektra per lading, gemeten tijdens de lading" + (", met de kosten eronder." if tariff else "."),
        )
        # Only charges with both a rise and measured electricity: one without a power reading says nothing.
        both = (df["rise"] > 0) & (df["kwh"] > 0)
        per_k = df["kwh"][both].sum() / df["rise"][both].sum() if both.any() else None
        col[3].metric(
            "Per graad opwarming",
            "–" if per_k is None else f"{c.nl(per_k, 2)} kWh/K",
            help="Elektra per graad dat de laadtemperatuur steeg, over de ladingen met een kWh-meting; hoger "
            "betekent een duurdere lading (ELK, hoge temperatuur)",
        )
    reached = None
    if stop_t is not None and df["charge_max"].notna().any():
        reached = df["charge_max"] >= stop_t - STOP_MARGIN_K
    periodic = periodic_charges(data, df)
    if periodic is not None and periodic.any():
        last = df["start"][periodic].iloc[-1]
        st.caption(
            f"{int(periodic.sum())} keer periodiek verhogen (legionella) in deze periode, het laatst op "
            f"{last:%d-%m %H:%M}. Die ladingen gaan heter en kosten meer per graad; ze staan gemarkeerd in de tabel."
            + next_periodic_text(last, data.value("dhw_periodic_interval"))
        )
    table = pd.DataFrame(
        {
            "Start": df["start"].dt.strftime("%d-%m %H:%M"),
            "Duur (min)": df["minutes"].round(0),
            "Laad voor (°C)": df["charge_start"].round(1),
            "Laad na (°C)": df["charge_end"].round(1),
            "Opwarming (K)": df["rise"].round(1),
            "Laad max (°C)": df["charge_max"].round(1),
            "Boven na (°C)": df["top_end"].round(1),
            "Max Hz": df["max_hz"].round(0),
            "kWh": df["kwh"].round(2) if has_kwh else None,
            "ELK (min)": df["aux_minutes"].round(0),
            "Stop gehaald": reached,
            "Periodiek": periodic,
        }
    )
    table = table.dropna(axis=1, how="all").iloc[::-1]
    c.table(table, help=CHARGE_HELP, hide_index=True, width="stretch", height=min(400, 38 + 35 * len(table)))
    st.caption(
        "Laad voor en na: de eerste en laatste meting van de laadvoeler (BT6) tijdens de lading; daarop start en "
        "stopt de pomp. Boiler boven (BT7) zit in de warme bovenlaag en stijgt bij een lading nauwelijks. "
        + (
            f"'Stop gehaald': de laadtemperatuur kwam tot op {c.nl(STOP_MARGIN_K)} K van de huidige stoptemperatuur "
            f"({c.nl(stop_t)} °C); een lading die eerder stopte, is bijvoorbeeld afgebroken door SG Ready of "
            "verwarmingsvraag. "
            if reached is not None
            else ""
        )
        + "Ladingen met ELK-minuten kosten veel meer elektra per graad."
    )


def next_periodic_text(last: pd.Timestamp, interval_days: float | None) -> str:
    """When the next periodic increase is due: the last one plus the interval the pump is set to."""
    if not interval_days:
        return ""
    due = last + pd.Timedelta(days=interval_days)
    return f" De volgende is rond {due:%d-%m} (elke {interval_days:.0f} dagen)."


def periodic_charges(data: c.Data, df: pd.DataFrame) -> pd.Series | None:
    """Which charges were the periodic increase (legionella): they reached its stop temperature, well above the
    normal one. None when the pump does not tell whether periodic increase is on and to what temperature."""
    stop = data.value("dhw_periodic_stop")
    if stop is None or data.value("dhw_periodic") == 0:
        return None
    hottest = df["charge_max"].fillna(df["top_end"])
    periodic = hottest >= stop - PERIODIC_MARGIN_K
    reg = data.reg("sg_ready_state")
    if reg is not None and reg.enum:
        # SG Ready low price and overcapacity raise the hot water temperature too: such a charge is not the
        # periodic increase, even when it gets as hot.
        normal = next((k for k, v in reg.enum.items() if v.lower().startswith("normaal")), None)
        sg = data.changes("sg_ready_state", int(df["start"].min().timestamp()))
        if normal is not None and not sg.empty:
            at_start = sg.reindex(sg.index.union(df["start"])).ffill().reindex(df["start"])
            periodic &= (at_start.isna() | (at_start == normal)).to_numpy()
    return periodic


def cooling(data: c.Data, since: int, hw_spans: pd.DataFrame) -> None:
    """Between charges the boiler cools: slowly by standing loss, in steps when hot water is drawn off."""
    if not data.has("dhw_top"):
        return
    top = data.series(["dhw_top"], since)
    if top.empty:
        return
    buckets = a.boiler_cooling(top["dhw_top"], hw_spans)
    days = a.cooling_per_day(buckets)
    if days.empty:
        return
    st.subheader("Afkoeling: stilstand en tappen")
    volume = c.settings().dhw_volume_l
    today = days.iloc[-1]
    rate = days["standby_k_per_h"].dropna()
    total = days[["standby_k", "tap_k"]].sum()
    col = st.columns(3)
    watts = f" (≈ {c.nl(rate.median() * volume * WH_PER_LITRE_K, 0)} W)" if volume and not rate.empty else ""
    col[0].metric(
        "Stilstandsverlies",
        "–" if rate.empty else f"{c.nl(rate.median(), 2)} K/uur{watts}",
        help="Mediaan per dag over de gekozen periode: hoe snel de boiler afkoelt als er niet getapt of geladen wordt",
    )
    col[1].metric(
        "Tapmomenten vandaag",
        int(today["taps"]),
        help="Keren dat boiler boven vandaag duidelijk zakte doordat er warm water werd gebruikt.",
    )
    if volume and len(days) > 1:
        full = days.iloc[:-1]  # finished days
        loss_kwh = full["standby_k"].mean() * volume * WH_PER_LITRE_K / 1000
        tap_kwh = full["tap_k"].mean() * volume * WH_PER_LITRE_K / 1000
        st.caption(
            f"Met {c.nl(volume, 0)} liter: per dag gemiddeld {c.nl(loss_kwh, 2)} kWh warmte verloren door stilstand "
            f"en {c.nl(tap_kwh, 2)} kWh als warm water getapt (warmte, geen elektra; de pomp maakt die warmte met "
            "minder stroom)."
        )
    if total.sum() > 0:
        col[2].metric(
            "Afkoeling door stilstand",
            f"{total['standby_k'] / total.sum() * 100:.0f}%",
            help="Aandeel van alle afkoeling buiten ladingen in de gekozen periode; de rest is tappen",
        )
    if len(days) > 1:
        labels = c.day_labels(days.index)
        fig = go.Figure()
        fig.add_trace(go.Bar(x=labels, y=days["standby_k"], name="stilstand", marker_color=c.COLORS["target"]))
        fig.add_trace(go.Bar(x=labels, y=days["tap_k"], name="tappen", marker_color=c.COLORS["dhw"]))
        fig.update_yaxes(title_text="K afkoeling", rangemode="tozero")
        c.mark(fig, data.marks(since, DHW_SETTINGS), c.on_days(days.index, labels))
        c.show(c.layout(fig, height=280, title="Afkoeling per dag", barmode="stack"))
    taps = buckets[buckets["kind"] == a.TAPPING]
    if not taps.empty:
        per_hour = taps["drop"].groupby(taps.index.hour).agg(["size", "sum"]).reindex(range(24), fill_value=0)
        fig = go.Figure(
            go.Bar(
                x=[f"{h:02d}" for h in per_hour.index],
                y=per_hour["sum"],
                marker_color=c.COLORS["dhw"],
                customdata=per_hour["size"],
                hovertemplate="%{x}:00 – %{customdata}× getapt, %{y:.1f} K<extra></extra>",
            )
        )
        fig.update_xaxes(title_text="uur van de dag")
        fig.update_yaxes(title_text="K afkoeling", rangemode="tozero")
        c.show(c.layout(fig, height=260, title="Wanneer wordt er getapt?", hovermode="closest"))
    st.caption(
        "Buiten ladingen wordt elke 10 minuten gekeken hoeveel boiler boven daalt: meer dan 0,5 K is tappen, minder "
        "is stilstandsverlies. Kort na een lading telt niet mee, dan zakt de temperatuur nog na. "
        + (
            "Omgerekend naar warmte met de inhoud van de boiler, als geheel even warm gerekend: een schatting. "
            if volume
            else "In graden, niet in kWh: vul op Instellingen de inhoud van de boiler in voor watt en kWh. "
        )
        + "Een hoog stilstandsverlies wijst op slechte isolatie of een circulatieleiding."
    )

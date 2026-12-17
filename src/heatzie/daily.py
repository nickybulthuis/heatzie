"""One summary row per local day: energy, running time, counts, temperatures and how complete the data was.

Raw samples go after a week and aggregates after two years, and summing a year
of 5-minute averages on every page view is slow. So the collector stores a row
per finished day in the ``daily`` table (``Store.save_daily``) and keeps it
without an end date; the UI adds today (and any day the collector has not
summarised yet) from the samples themselves, with the same function.

Everything here is pure pandas, shared by the collector and the UI.
"""

from __future__ import annotations

import pandas as pd

from heatzie import analysis as a
from heatzie import events as ev

# Raise when a key is added or computed differently: the collector then summarises every day again. Days whose
# raw samples are gone keep the values they had and only get the keys they lacked (aggregates are coarser).
VERSION = 3

# The pump's energy log: each register holds the kWh of the last hour.
ENERGY_LOG = (
    "heat_produced_heating",
    "heat_produced_dhw",
    "energy_used_heating",
    "energy_used_dhw",
    "aux_energy_heating",
    "aux_energy_dhw",
)
# Sampled roles and logged states a summary uses; each is optional.
SAMPLED = (
    "meter_energy",
    "meter_power",
    "electric_power",
    "compressor_hz",
    "outdoor_temp",
    "supply_temp",
    "return_temp",
    "compressor_starts",
    "compressor_hours_dhw",
    *ENERGY_LOG,
)
STATES = ("priority", "aux_heater", "defrosting")

# Key -> Dutch description (for tables and the CSV export).
KEYS: dict[str, str] = {
    "kwh": "Elektra (kWh)",
    "kwh_dhw": "Elektra warm water (kWh)",
    "compressor_h": "Compressor (uur)",
    "compressor_dhw_h": "Compressor warm water (uur)",
    "aux_h": "Bijverwarming (uur)",
    "aux_step_h": "Bijverwarming (trap-uren)",
    "starts": "Compressorstarts",
    "runs": "Compressorruns",
    "short_runs": "Korte runs (< 10 min)",
    "dhw_charges": "Warmwaterladingen",
    "defrosts": "Ontdooiingen",
    "defrost_h": "Ontdooien (uur)",
    "outdoor_mean": "Buiten gemiddeld (°C)",
    "outdoor_min": "Buiten min (°C)",
    "outdoor_max": "Buiten max (°C)",
    "supply_mean": "Aanvoer gemiddeld (°C)",
    "supply_heating_mean": "Aanvoer tijdens verwarmen (°C)",
    "return_mean": "Retour gemiddeld (°C)",
    # The pump's own energy log: estimates by the pump, not measured (there is no heat meter).
    "log_heat_kwh": "Warmte volgens de pomp, schatting (kWh)",
    "log_heat_kwh_dhw": "Warmte warm water volgens de pomp, schatting (kWh)",
    "log_kwh": "Elektra volgens het energielog van de pomp (kWh)",
    "log_kwh_dhw": "Elektra warm water volgens het energielog (kWh)",
    "log_aux_kwh": "Elektra bijverwarming volgens het energielog (kWh)",
    "log_aux_kwh_dhw": "Elektra bijverwarming warm water volgens het energielog (kWh)",
    "coverage": "Dekking (0-1)",
}
# Energy log key -> the roles it adds up (heating plus hot water).
LOG_KEYS: dict[str, tuple[str, ...]] = {
    "log_heat_kwh": ("heat_produced_heating", "heat_produced_dhw"),
    "log_heat_kwh_dhw": ("heat_produced_dhw",),
    "log_kwh": ("energy_used_heating", "energy_used_dhw"),
    "log_kwh_dhw": ("energy_used_dhw",),
    "log_aux_kwh": ("aux_energy_heating", "aux_energy_dhw"),
    "log_aux_kwh_dhw": ("aux_energy_dhw",),
}
# Durations and counts are 0 on a day with data but nothing running; means stay empty without data.
ZERO_WHEN_IDLE = (
    "kwh_dhw",
    "compressor_h",
    "compressor_dhw_h",
    "aux_h",
    "aux_step_h",
    "runs",
    "short_runs",
    "dhw_charges",
    "defrosts",
    "defrost_h",
)
SHORT_RUN_MIN = 10.0  # a compressor run shorter than this counts as short cycling

COMPLETE = 0.9  # a day with at least this share of its hours measured counts as complete


def empty() -> pd.DataFrame:
    return pd.DataFrame(columns=list(KEYS), dtype=float)


def day_hours(days: pd.DatetimeIndex) -> pd.Series:
    """Hours in each local day: 24, or 23 and 25 on the days the clocks change."""
    return pd.Series([((d + pd.DateOffset(days=1)) - d).total_seconds() / a.HOUR for d in days], index=days)


def coverage(index: pd.DatetimeIndex, max_gap_s: float) -> pd.Series:
    """Share of each local day covered by samples (0..1): gaps longer than ``max_gap_s`` do not count."""
    if len(index) == 0:
        return pd.Series(dtype=float)
    index = index.unique().sort_values()
    steps = a.step_durations(index, max_gap_s)
    hours = steps.groupby(index.normalize()).sum() / a.HOUR
    return (hours / day_hours(hours.index)).clip(upper=1.0)


def summarize(
    df: pd.DataFrame,
    states: dict[str, pd.Series],
    start: pd.Timestamp,
    end: pd.Timestamp,
    max_gap_s: float,
) -> pd.DataFrame:
    """Rows: local midnight of each day in [start, end) that has data; columns: ``KEYS`` (empty when unknown).

    ``df`` has a column per sampled role and a local-time index; ``states`` the change log per state role."""
    columns: dict[str, pd.Series] = {}
    if not df.empty:
        columns["coverage"] = coverage(df.dropna(how="all").index, max_gap_s)
    hw = None
    if "priority" in states:
        prio = a.intervals_from_changes(states["priority"], start, end)
        hw = a.where(prio, lambda v: v == ev.PRIO_HOT_WATER)
        columns["dhw_charges"] = a.entries_per_day(prio[prio["start"] > start], ev.PRIO_HOT_WATER).astype(float)
    # Electricity: an external kWh meter beats the pump's own power register; its running total beats
    # integrating its power (no gaps, no sampling error).
    power_role = next((r for r in ("meter_power", "electric_power") if r in df and df[r].notna().any()), None)
    if power_role is not None:
        power = df[power_role].dropna()
        columns["kwh"] = a.kwh_per_day(power, max_gap_s)
        if "meter_energy" in df and df["meter_energy"].notna().any():
            columns["kwh"] = a.counter_per_day(df["meter_energy"])
        if hw is not None:
            kwh = a.energy_kwh(power, max_gap_s)[a.in_spans(power.index, hw)]
            columns["kwh_dhw"] = kwh.groupby(kwh.index.normalize()).sum()
    if "compressor_hz" in df:
        hz = df["compressor_hz"].dropna()
        steps = a.step_durations(hz.index, max_gap_s)
        running = steps[hz > 0]
        columns["compressor_h"] = running.groupby(running.index.normalize()).sum() / a.HOUR
        if hw is not None:
            dhw = steps[(hz > 0) & a.in_spans(hz.index, hw)]
            columns["compressor_dhw_h"] = dhw.groupby(dhw.index.normalize()).sum() / a.HOUR
        runs = ev.compressor_runs(df[["compressor_hz"]], None, max_gap_s)
        runs = runs[runs["start"] > hz.index[0]] if not runs.empty else runs  # not one cut off by the window
        if not runs.empty:
            day = runs["start"].dt.normalize()
            columns["runs"] = runs.groupby(day).size().astype(float)
            columns["short_runs"] = (runs["minutes"] < SHORT_RUN_MIN).groupby(day).sum().astype(float)
        if "supply_temp" in df:
            # Supply while the compressor heats the house (not hot water): with the outdoor temperature this is
            # the lift the compressor works against.
            heats = hz > 0
            if hw is not None:
                heats &= ~a.in_spans(hz.index, hw)
            heating = df.loc[hz.index, "supply_temp"][heats]
            heating = heating.dropna()
            columns["supply_heating_mean"] = heating.groupby(heating.index.normalize()).mean()
    if "compressor_dhw_h" not in columns and "compressor_hours_dhw" in df:
        # Without a priority log: the pump's own counter (whole hours, so coarse per day).
        columns["compressor_dhw_h"] = a.counter_per_day(df["compressor_hours_dhw"])
    if "compressor_starts" in df:
        columns["starts"] = a.counter_per_day(df["compressor_starts"])
    if "aux_heater" in states:
        aux = a.intervals_from_changes(states["aux_heater"], start, end)
        columns["aux_h"] = a.hours_per_day(a.where(aux, lambda v: v > 0))
        columns["aux_step_h"] = a.value_hours_per_day(aux)
    if "defrosting" in states:
        defrost = a.intervals_from_changes(states["defrosting"], start, end)
        columns["defrosts"] = a.entries_per_day(defrost[defrost["start"] > start], 1).astype(float)
        columns["defrost_h"] = a.hours_per_day(a.where(defrost, lambda v: v >= 1))
    for key, roles in LOG_KEYS.items():
        parts = [a.hourly_log_per_day(df[r]) for r in roles if r in df and df[r].notna().any()]
        if parts:
            columns[key] = pd.concat(parts, axis=1).sum(axis=1, min_count=1)
    for role, key in (("outdoor_temp", "outdoor"), ("supply_temp", "supply"), ("return_temp", "return")):
        if role in df:
            series = df[role].dropna()
            by_day = series.groupby(series.index.normalize())
            columns[f"{key}_mean"] = by_day.mean()
            if key == "outdoor":
                columns["outdoor_min"], columns["outdoor_max"] = by_day.min(), by_day.max()

    if not columns or "coverage" not in columns:
        # A date index even without days, so callers can compare it with timestamps (a span without data).
        return empty().set_axis(pd.DatetimeIndex([], tz=start.tz))
    days = columns["coverage"].index
    out = pd.DataFrame({k: v.reindex(days) for k, v in columns.items()}, index=days)
    out = out[(out.index >= start.normalize()) & (out.index < end)]
    out = out.fillna({k: 0.0 for k in ZERO_WHEN_IDLE if k in out})
    if "kwh_dhw" in out and "kwh" not in out:
        out = out.drop(columns="kwh_dhw")
    return out.reindex(columns=list(KEYS)).astype(float)


def to_rows(days: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Day ('YYYY-MM-DD') -> {key: value} for the store, without empty values."""
    return {
        f"{day:%Y-%m-%d}": {k: round(float(v), 4) for k, v in row.items() if pd.notna(v)}
        for day, row in days.iterrows()
    }


def from_rows(rows: list[tuple[str, str, float | None]], tz) -> pd.DataFrame:
    """Stored (day, key, value) rows back into a frame indexed by local midnight."""
    if not rows:
        return empty().set_axis(pd.DatetimeIndex([], tz=tz))
    df = pd.DataFrame(rows, columns=["day", "key", "value"]).pivot_table(
        index="day", columns="key", values="value", aggfunc="last"
    )
    df.index = pd.DatetimeIndex([pd.Timestamp(d).tz_localize(tz) for d in df.index])
    return df.reindex(columns=list(KEYS)).astype(float)

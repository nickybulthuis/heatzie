"""Pure pandas helpers behind the dashboard pages (no Streamlit here, so they are testable).

Conventions:
- a *series* is a pandas Series with a tz-aware DatetimeIndex, sorted;
- *intervals* is a DataFrame with columns start, end, value (tz-aware), built
  from the state change log: each state lasts until the next change.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

HOUR = 3600.0


def step_durations(index: pd.DatetimeIndex, max_gap_s: float) -> pd.Series:
    """Seconds each sample stands for (until the next one), capped so gaps in the data do not count."""
    if len(index) == 0:
        return pd.Series(dtype=float, index=index)
    secs = pd.Series(index, index=index).diff().shift(-1).dt.total_seconds()
    typical = secs.median() if secs.notna().any() else 0.0
    return secs.fillna(min(typical, max_gap_s)).clip(upper=max_gap_s)


def kwh_per_day(power_w: pd.Series, max_gap_s: float) -> pd.Series:
    """Integrate a power series (W) to kWh per local calendar day."""
    power_w = power_w.dropna()
    if power_w.empty:
        return pd.Series(dtype=float)
    wh = power_w * step_durations(power_w.index, max_gap_s) / HOUR
    return (wh.groupby(power_w.index.normalize()).sum() / 1000).rename("kWh")


def counter_per_day(counter: pd.Series) -> pd.Series:
    """Daily increase of a running total (compressor starts, operating hours, a kWh meter).

    Sums the steps up between samples, so a counter that jumps back (a meter replaced or reset) costs nothing
    instead of hiding the whole day. The step across midnight counts for the day it ends in."""
    counter = counter.dropna()
    if counter.empty:
        return pd.Series(dtype=float)
    steps = counter.diff().fillna(0.0).clip(lower=0)
    return steps.groupby(counter.index.normalize()).sum()


def hourly_log_per_day(last_hour: pd.Series) -> pd.Series:
    """Daily sum of a register that holds the energy of the last hour (the pump's energy log).

    Every sample during an hour shows the hour before it, so take the median per clock hour, count it for the
    hour before and add those up per local day. Hours without a sample count as nothing; the coverage of the
    day says how complete it is. Grouped in UTC, so the extra hour when the clocks go back is not merged."""
    last_hour = last_hour.dropna()
    if last_hour.empty:
        return pd.Series(dtype=float)
    tz = last_hour.index.tz
    utc = last_hour.tz_convert("UTC") if tz is not None else last_hour
    per_hour = utc.groupby(utc.index.floor("h")).median()
    per_hour.index = per_hour.index - pd.Timedelta(hours=1)
    if tz is not None:
        per_hour.index = per_hour.index.tz_convert(tz)
    return per_hour.groupby(per_hour.index.normalize()).sum()


def daily_mean(series: pd.Series) -> pd.Series:
    series = series.dropna()
    return series.groupby(series.index.normalize()).mean()


def intervals_from_changes(changes: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Turn a change log (value at each change) into intervals clipped to [start, end)."""
    empty = pd.DataFrame(
        {
            "start": pd.Series(dtype=f"datetime64[ns, {start.tz}]"),
            "end": pd.Series(dtype=f"datetime64[ns, {start.tz}]"),
            "value": pd.Series(dtype=float),
        }
    )
    changes = changes.sort_index()
    if changes.empty:
        return empty
    starts = changes.index.to_series()
    ends = pd.Series([*starts.iloc[1:], end], index=starts.index)
    df = pd.DataFrame(
        {"start": starts.clip(lower=start).array, "end": ends.clip(upper=end).array, "value": changes.to_numpy()}
    )
    df = df[df["end"] > df["start"]].reset_index(drop=True)
    return df if not df.empty else empty


def split_at_midnight(intervals: pd.DataFrame) -> pd.DataFrame:
    """Split intervals that cross local midnight so each piece belongs to one day."""
    rows = []
    for start, end, value in intervals[["start", "end", "value"]].itertuples(index=False):
        while start.normalize() < end.normalize():
            # A calendar day, not 24 hours: DST days last 23 or 25 hours.
            midnight = start.normalize() + pd.DateOffset(days=1)
            rows.append((start, midnight, value))
            start = midnight
        if end > start:
            rows.append((start, end, value))
    return pd.DataFrame(rows, columns=["start", "end", "value"])


def hours_per_state_per_day(intervals: pd.DataFrame) -> pd.DataFrame:
    """Rows: local day; columns: state value; cells: hours."""
    if intervals.empty:
        return pd.DataFrame()
    pieces = split_at_midnight(intervals)
    pieces["day"] = pieces["start"].dt.normalize()
    pieces["hours"] = (pieces["end"] - pieces["start"]).dt.total_seconds() / HOUR
    return pieces.pivot_table(index="day", columns="value", values="hours", aggfunc="sum", fill_value=0.0)


def entries_per_day(intervals: pd.DataFrame, value: float) -> pd.Series:
    """How often the state became ``value`` per day (for example: hot water charges)."""
    if intervals.empty:
        return pd.Series(dtype=int)
    hits = intervals[intervals["value"] == value]
    # An interval that starts exactly at the window start may be a continuation, still count it once.
    return hits.groupby(hits["start"].dt.normalize()).size().rename("count")


def where(intervals: pd.DataFrame, predicate) -> pd.DataFrame:
    """Merge consecutive intervals for which ``predicate(value)`` holds."""
    if intervals.empty:
        return intervals[["start", "end"]]
    keep = intervals[intervals["value"].map(predicate)]
    merged: list[list[pd.Timestamp]] = []
    for start, end in keep[["start", "end"]].itertuples(index=False):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return pd.DataFrame(merged, columns=["start", "end"])


def intersect(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Overlap of two sets of [start, end) intervals (each sorted and non-overlapping)."""
    out: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    i = j = 0
    a_rows = list(a[["start", "end"]].itertuples(index=False))
    b_rows = list(b[["start", "end"]].itertuples(index=False))
    while i < len(a_rows) and j < len(b_rows):
        start = max(a_rows[i].start, b_rows[j].start)
        end = min(a_rows[i].end, b_rows[j].end)
        if start < end:
            out.append((start, end))
        if a_rows[i].end < b_rows[j].end:
            i += 1
        else:
            j += 1
    return pd.DataFrame(out, columns=["start", "end"])


def hours_per_day(spans: pd.DataFrame) -> pd.Series:
    if spans.empty:
        return pd.Series(dtype=float)
    pieces = split_at_midnight(spans.assign(value=1.0))
    hours = (pieces["end"] - pieces["start"]).dt.total_seconds() / HOUR
    return hours.groupby(pieces["start"].dt.normalize()).sum().rename("hours")


def value_hours_per_day(intervals: pd.DataFrame) -> pd.Series:
    """Per local day the sum of value × hours: for additional heat steps, step-hours (× kW per step = kWh)."""
    if intervals.empty:
        return pd.Series(dtype=float)
    pieces = split_at_midnight(intervals)
    weighted = (pieces["end"] - pieces["start"]).dt.total_seconds() / HOUR * pieces["value"].clip(lower=0)
    return weighted.groupby(pieces["start"].dt.normalize()).sum()


def time_below(series: pd.Series, threshold: float, max_gap_s: float) -> float:
    """Hours the series spent at or below ``threshold``."""
    series = series.dropna()
    if series.empty:
        return 0.0
    secs = step_durations(series.index, max_gap_s)
    return float(secs[series <= threshold].sum() / HOUR)


def hours_below_per_day(series: pd.Series, threshold: float, max_gap_s: float) -> pd.Series:
    """Per local day the hours the series spent at or below ``threshold``."""
    series = series.dropna()
    if series.empty:
        return pd.Series(dtype=float)
    secs = step_durations(series.index, max_gap_s)
    below = secs.where(series <= threshold, 0.0)
    return below.groupby(series.index.normalize()).sum() / HOUR


def thin(df: pd.DataFrame, max_points: int = 2000) -> pd.DataFrame:
    """Average down to at most ``max_points`` rows so long periods stay fast to plot."""
    if len(df) <= max_points or df.empty:
        return df
    span = (df.index[-1] - df.index[0]).total_seconds()
    bucket = max(60, int(span / max_points))
    return df.resample(f"{bucket}s").mean().dropna(how="all")


def span_index(index: pd.DatetimeIndex, spans: pd.DataFrame) -> pd.Series:
    """Position of the [start, end) span (sorted, non-overlapping) each timestamp falls in, or -1."""
    if spans.empty or len(index) == 0:
        return pd.Series(-1, index=index, dtype=int)
    starts = pd.DatetimeIndex(spans["start"]).as_unit(index.unit)
    ends = pd.DatetimeIndex(spans["end"]).as_unit(index.unit)
    pos = starts.searchsorted(index, side="right") - 1
    inside = (pos >= 0) & (index < ends[pos.clip(min=0)])
    return pd.Series(np.where(inside, pos, -1), index=index)


def in_spans(index: pd.DatetimeIndex, spans: pd.DataFrame) -> pd.Series:
    """True for timestamps that fall inside one of the [start, end) spans (sorted, non-overlapping)."""
    return span_index(index, spans) >= 0


def max_gap_s(poll_interval: float) -> float:
    """Longest step between samples that still counts as continuous (aggregates are 5 min)."""
    return max(3 * poll_interval, 600.0)


def runs(flag: pd.Series, max_gap_s: float, min_samples: int = 1) -> pd.DataFrame:
    """[start, end) spans where a boolean series holds, split where the data has a gap.

    A span ends one sample step after its last true sample, so a single sample
    still counts for the time it stands for."""
    flag = flag.dropna().astype(bool)
    spans = []
    if flag.any():
        steps = step_durations(flag.index, max_gap_s)
        # A new run starts where the flag switches on or the data has a gap.
        gap = pd.Series(flag.index, index=flag.index).diff().dt.total_seconds().fillna(0) > max_gap_s
        run_id = ((flag != flag.shift(fill_value=False)) | gap).cumsum()
        for _, idx in flag[flag].groupby(run_id[flag]).groups.items():
            if len(idx) >= min_samples:
                spans.append((idx[0], idx[-1] + pd.Timedelta(seconds=float(steps[idx[-1]]))))
    dtype = flag.index.dtype if isinstance(flag.index, pd.DatetimeIndex) else "datetime64[ns, UTC]"
    out = pd.DataFrame(spans, columns=["start", "end"])
    return out.astype({"start": dtype, "end": dtype})


def per_span(df: pd.DataFrame, spans: pd.DataFrame, aggs: dict[str, tuple[str, str | Callable]]) -> pd.DataFrame:
    """Aggregate the samples inside each span: ``aggs`` maps an output name to (column, how).

    ``how`` is a pandas aggregation (max, mean, first, last, ..., or a function). Rows follow
    ``spans``; a span without samples, or a column that is missing, gives NaN."""
    out = pd.DataFrame(index=range(len(spans)))
    if spans.empty:
        return out.assign(**{name: pd.Series(dtype=float) for name in aggs})
    pos = span_index(df.index, spans) if not df.empty else pd.Series(dtype=int)
    for name, (column, how) in aggs.items():
        if column not in df:
            out[name] = float("nan")
            continue
        values = df[column][pos >= 0]
        out[name] = values.groupby(pos[pos >= 0]).agg(how).reindex(out.index).astype(float)
    return out


def energy_kwh(power_w: pd.Series, max_gap_s: float) -> pd.Series:
    """kWh each sample of a power series (W) stands for; sum it over any selection."""
    power_w = power_w.dropna()
    return power_w * step_durations(power_w.index, max_gap_s) / HOUR / 1000


def curve_by_outdoor(
    df: pd.DataFrame, x: str, columns: list[str], bin_width: float = 1.0, min_samples: int = 3
) -> pd.DataFrame:
    """Median of ``columns`` per outdoor temperature bin (bin centre as index), plus sample count.

    Used to show the heating curve the pump actually applies: calculated and
    actual supply temperature against outdoor temperature."""
    columns = [c for c in columns if c in df]
    data = df.dropna(subset=[x])
    if data.empty or not columns:
        return pd.DataFrame(columns=[*columns, "n"])
    bins = (data[x] / bin_width).round() * bin_width
    grouped = data[columns].groupby(bins)
    out = grouped.median()
    out["n"] = grouped.size()
    out = out[out["n"] >= min_samples]
    out.index.name = x
    return out.sort_index()


def span_minutes(spans: pd.DataFrame) -> pd.Series:
    """Duration of each [start, end) span in minutes, indexed by start."""
    if spans.empty:
        return pd.Series(dtype=float)
    return pd.Series(
        ((spans["end"] - spans["start"]).dt.total_seconds() / 60).to_numpy(),
        index=pd.DatetimeIndex(spans["start"]),
        name="minutes",
    )


def estimate_defrosts(df: pd.DataFrame, max_gap_s: float, min_samples: int = 2, margin_k: float = 0.5) -> pd.DataFrame:
    """Estimate defrosts for pumps without a defrost register.

    A reverse-cycle defrost takes heat from the heating water, so the supply
    drops below the return while the compressor keeps running. Runs of at least
    ``min_samples`` such samples count as one defrost. This is an estimate."""
    need = {"supply_temp", "return_temp", "compressor_hz"}
    if df.empty or not need <= set(df.columns):
        return pd.DataFrame(columns=["start", "end"])
    d = df[list(need)].dropna()
    flag = (d["supply_temp"] < d["return_temp"] - margin_k) & (d["compressor_hz"] > 0)
    return runs(flag, max_gap_s, min_samples)


def aux_around_defrosts(defrosts: pd.DataFrame, aux: pd.DataFrame, after_min: float = 15) -> pd.DataFrame:
    """Additional heat (ELK) during each defrost and in the recovery after it.

    ``defrosts`` and ``aux`` are [start, end) spans (``aux``: the heater on).
    Returns one row per defrost, indexed by its start, with the defrost length
    and the minutes of ELK during it and in the ``after_min`` minutes after it.
    The recovery window stops at the next defrost, so no minute counts twice."""
    cols = ["minutes", "aux_during", "aux_after"]
    if defrosts.empty:
        return pd.DataFrame(columns=cols, index=pd.DatetimeIndex([], name="start"))
    rows = []
    starts = list(defrosts["start"])
    for i, (start, end) in enumerate(defrosts[["start", "end"]].itertuples(index=False)):
        after_end = end + pd.Timedelta(minutes=after_min)
        if i + 1 < len(starts):
            after_end = min(after_end, starts[i + 1])
        during = _overlap_minutes(aux, start, end)
        after = _overlap_minutes(aux, end, after_end) if after_end > end else 0.0
        rows.append(((end - start).total_seconds() / 60, during, after))
    return pd.DataFrame(rows, columns=cols, index=pd.DatetimeIndex(starts, name="start"))


def _overlap_minutes(spans: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> float:
    if spans.empty:
        return 0.0
    lo = spans["start"].where(spans["start"] > start, start)
    hi = spans["end"].where(spans["end"] < end, end)
    seconds = (hi - lo).dt.total_seconds()
    return float(seconds[seconds > 0].sum() / 60)


STANDBY, TAPPING = "stilstand", "tappen"


def boiler_cooling(
    top: pd.Series,
    charging: pd.DataFrame,
    bucket_min: int = 10,
    tap_k: float = 0.5,
    settle_min: int = 30,
    max_gap_s: float = 900,
) -> pd.DataFrame:
    """How the boiler cools between charges: standing loss or hot water being drawn off.

    Steps between two samples of the boiler top temperature, at most
    ``max_gap_s`` apart, are summed per ``bucket_min`` bucket: a drop of more
    than ``tap_k`` is tapping, anything less standing loss.

    Charges, and ``settle_min`` after each (the temperature settles then), are
    left out, with two exceptions so taps are not missed: the step into a
    charge counts when it is a drop (a big tap starts a charge within seconds,
    often before the next sample), and a sudden drop of more than ``tap_k``
    in one step during a charge counts as tapping.
    Returns per bucket (indexed by its start): drop (K, positive = cooler),
    hours (time covered by steps outside charges) and kind."""
    top = top.dropna()
    columns = {"drop": pd.Series(dtype=float), "hours": pd.Series(dtype=float), "kind": pd.Series(dtype=str)}
    if len(top) < 2:
        return pd.DataFrame(columns)
    busy = charging[["start", "end"]] if not charging.empty else charging
    if not busy.empty:
        busy = busy.assign(end=busy["end"] + pd.Timedelta(minutes=settle_min))
        busy = where(busy.assign(value=1.0), lambda v: True)  # merge spans the settle time made overlap
    in_charge = in_spans(top.index, busy)
    secs = pd.Series(top.index, index=top.index).diff().dt.total_seconds()
    drop = -top.diff()
    near = secs <= max_gap_s
    prev_free = ~in_charge.shift(fill_value=True)
    free = near & prev_free & ~in_charge  # wholly outside charges: the net change counts, so noise cancels out
    entering = near & prev_free & in_charge & (drop > 0)
    sudden = near & ~prev_free & (drop > tap_k)
    steps = pd.DataFrame({"drop": drop.where(free | entering | sudden), "hours": (secs / HOUR).where(free)}).dropna(
        how="all"
    )
    if steps.empty:
        return pd.DataFrame(columns)
    buckets = steps.resample(f"{bucket_min}min").sum(min_count=1).dropna(subset=["drop"])
    buckets["hours"] = buckets["hours"].fillna(0.0)
    buckets["drop"] = buckets["drop"].clip(lower=0)  # a rise outside a charge is noise or mixing, not a loss
    buckets["kind"] = pd.Series(STANDBY, index=buckets.index).where(buckets["drop"] <= tap_k, TAPPING)
    return buckets


def cooling_per_day(cooling: pd.DataFrame) -> pd.DataFrame:
    """Per local day: K lost standing, K lost to tapping, standing loss in K per hour, and tapping moments."""
    if cooling.empty:
        return pd.DataFrame(columns=["standby_k", "tap_k", "standby_k_per_h", "taps"])
    day = cooling.index.normalize()
    standby = cooling["kind"] == STANDBY
    tap = ~standby
    # Consecutive tapping buckets are one tapping moment.
    starts = tap & ~tap.shift(fill_value=False)
    hours = cooling["hours"].where(standby, 0).groupby(day).sum()
    out = pd.DataFrame(
        {
            "standby_k": cooling["drop"].where(standby, 0).groupby(day).sum(),
            "tap_k": cooling["drop"].where(tap, 0).groupby(day).sum(),
            "taps": starts.groupby(day).sum(),
        }
    )
    out["standby_k_per_h"] = (out["standby_k"] / hours).where(hours > 0)
    return out[["standby_k", "tap_k", "standby_k_per_h", "taps"]]


# --- indoor against outdoor: does the heating curve suit the house? ------------------------------------------------

HEATING_SEASON_MAX = 15.0  # °C daily mean outdoors; above it the pump hardly heats and sun and people decide indoors


def _nl(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def daily_indoor_outdoor(
    indoor: pd.DataFrame, outdoor: pd.Series, min_hours: int = 18, max_outdoor: float = HEATING_SEASON_MAX
) -> pd.DataFrame:
    """Per day the mean outdoor temperature, the mean of the house and of each room, from hourly means.

    ``indoor`` has a column per room; ``outdoor`` the outdoor temperature, both hourly. A day counts only with at
    least ``min_hours`` hours of outdoor data and of the house (a room with fewer hours is left empty that day), and
    only in the heating season: days with a mean outdoor temperature above ``max_outdoor`` are left out."""
    if indoor.empty or outdoor.dropna().empty:
        return pd.DataFrame(columns=["outdoor", "house"])
    hourly = indoor.resample("1h").mean()
    out_h = outdoor.resample("1h").mean()
    day = lambda s: s.resample("1D")  # noqa: E731 - local days, the index is tz-aware
    rooms = day(hourly).mean().where(day(hourly).count() >= min_hours)
    house = day(hourly.mean(axis=1)).mean().where(day(hourly.mean(axis=1)).count() >= min_hours)
    out = pd.DataFrame({"outdoor": day(out_h).mean().where(day(out_h).count() >= min_hours), "house": house})
    out = out.join(rooms).dropna(subset=["outdoor", "house"])
    return out[out["outdoor"] <= max_outdoor]


def indoor_slope(days: pd.DataFrame, column: str = "house", min_days: int = 7, min_range: float = 4.0) -> float | None:
    """How many K indoors change per K outdoors (least squares over the days), or None with too few days or too
    small a spread of outdoor temperatures to tell. Positive: indoors gets colder when it gets colder outside."""
    if column not in days:
        return None
    d = days[["outdoor", column]].dropna()
    if len(d) < min_days or d["outdoor"].max() - d["outdoor"].min() < min_range:
        return None
    return float(np.polyfit(d["outdoor"], d[column], 1)[0])


def curve_verdict(
    slope: float | None, mean_indoor: float, target: float, slope_tol: float = 0.1, level_tol: float = 0.5
) -> tuple[str, str]:
    """(kind, text) on the heating curve from how indoors follows outdoors and how far it is from ``target``.

    kind is one of ``unknown``, ``flat`` (curve too flat), ``steep`` (too steep), ``high`` / ``low`` (right shape,
    shift it) and ``ok``. A slope within ``slope_tol`` K per K counts as level: over 10 K outdoors at most 1 K
    indoors."""
    if slope is None:
        return "unknown", "Nog te weinig stookdagen met verschillende buitentemperaturen om iets te zeggen."
    per10 = abs(slope) * 10
    if slope > slope_tol:
        return "flat", (
            f"Bij kouder weer wordt het binnen kouder: per 10 °C kouder buiten ongeveer {_nl(per10)} °C kouder binnen. "
            "De stooklijn is waarschijnlijk te vlak: een hoger stooklijnnummer geeft meer aanvoer als het vriest."
        )
    if slope < -slope_tol:
        return "steep", (
            f"Bij kouder weer wordt het binnen warmer: per 10 °C kouder buiten ongeveer {_nl(per10)} °C warmer binnen. "
            "De stooklijn is waarschijnlijk te steil: een lager stooklijnnummer is dan zuiniger."
        )
    diff = mean_indoor - target
    if diff > level_tol:
        return "high", (
            f"Binnen blijft het bij elk weer even warm, gemiddeld {_nl(diff)} °C boven je doel. De vorm van de "
            "stooklijn klopt; met een lagere verschuiving bespaar je zonder dat het bij kou tekortschiet."
        )
    if diff < -level_tol:
        return "low", (
            f"Binnen blijft het bij elk weer even warm, gemiddeld {_nl(-diff)} °C onder je doel. De vorm van de "
            "stooklijn klopt; een hogere verschuiving brengt het hele huis omhoog."
        )
    return "ok", "Binnen blijft het bij elk weer rond je doel: de stooklijn past bij dit huis."


# --- degree days and before/after comparisons -----------------------------------------------------------------------

DEGREE_DAY_BASE = 18.0  # °C; the usual Dutch base for heating degree days


def degree_days(outdoor_mean: pd.Series, base: float = DEGREE_DAY_BASE) -> pd.Series:
    """Heating degree days per day from the daily mean outdoor temperature: how far it stayed below ``base``."""
    return (base - outdoor_mean).clip(lower=0)


def _per(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator and denominator > 0 else float("nan")


def period_figures(
    days: pd.DataFrame, base: float = DEGREE_DAY_BASE, aux_step_kw: float | None = None
) -> dict[str, float]:
    """Figures for one stretch of day summaries (``heatzie.daily`` keys), made comparable across weather:
    per day, per degree day and as shares. Empty (NaN) where the data lacks what a figure needs.

    ``aux_step_kw`` (power of one additional heat step) turns step-hours into an estimated kWh."""
    n = len(days)
    nan = float("nan")

    def total(key: str) -> float:
        return float(days[key].sum(min_count=1)) if key in days else nan

    def mean(key: str) -> float:
        return float(days[key].mean()) if key in days else nan

    hdd = float(degree_days(days["outdoor_mean"], base).sum(min_count=1)) if "outdoor_mean" in days else nan
    kwh, kwh_dhw = total("kwh"), total("kwh_dhw")
    kwh_heat = kwh - kwh_dhw if pd.notna(kwh_dhw) else kwh
    comp, comp_dhw = total("compressor_h"), total("compressor_dhw_h")
    aux_h, starts = total("aux_h"), total("starts")
    aux_kwh = total("aux_step_h") * aux_step_kw if aux_step_kw else nan
    lift = nan
    if {"supply_heating_mean", "outdoor_mean", "compressor_h"} <= set(days.columns):
        hours = days["compressor_h"] - (days["compressor_dhw_h"].fillna(0) if "compressor_dhw_h" in days else 0)
        d = pd.DataFrame({"lift": days["supply_heating_mean"] - days["outdoor_mean"], "w": hours.clip(lower=0)})
        d = d.dropna()
        lift = float((d["lift"] * d["w"]).sum() / d["w"].sum()) if d["w"].sum() > 0 else nan
    return {
        "days": float(n),
        "outdoor_mean": mean("outdoor_mean"),
        "degree_days": hdd,
        "degree_days_per_day": _per(hdd, n),
        "kwh_per_day": _per(kwh, n),
        "kwh_per_degree_day": _per(kwh, hdd),
        "kwh_heat_per_degree_day": _per(kwh_heat, hdd),
        "compressor_h_per_degree_day": _per(comp, hdd),
        "dhw_share": _per(kwh_dhw, kwh),
        "aux_share_time": _per(aux_h, comp + aux_h if pd.notna(aux_h) else nan),
        "aux_kwh_per_day": _per(aux_kwh, n),
        "aux_share_energy": _per(aux_kwh, kwh),
        "starts_per_day": _per(starts, n),
        "starts_per_hour": _per(starts, comp),
        "minutes_per_start": _per(comp * 60, starts),
        "short_run_share": _per(total("short_runs"), total("runs")),
        "defrost_share": _per(total("defrost_h"), comp),
        "aux_h_per_day": _per(aux_h, n),
        "supply_mean": mean("supply_mean"),
        "supply_heating_mean": mean("supply_heating_mean"),
        "lift": lift,
        "dhw_charges_per_day": _per(total("dhw_charges"), n),
        "compressor_dhw_share": _per(comp_dhw, comp),
    }


def complete_days(days: pd.DataFrame, min_coverage: float = 0.9) -> pd.DataFrame:
    """Only days measured (almost) completely."""
    return days[days["coverage"] >= min_coverage] if "coverage" in days else days


def per_week(
    days: pd.DataFrame, base: float = DEGREE_DAY_BASE, aux_step_kw: float | None = None, min_days: int = 4
) -> pd.DataFrame:
    """``period_figures`` per week (Monday to Sunday) of complete days; weeks with fewer than ``min_days`` such
    days are left out. Indexed by the Monday."""
    days = complete_days(days)
    if days.empty:
        return pd.DataFrame()
    monday = days.index.normalize() - pd.to_timedelta(days.index.day_of_week, unit="D")
    rows = {
        week: period_figures(group, base, aux_step_kw) for week, group in days.groupby(monday) if len(group) >= min_days
    }
    return pd.DataFrame.from_dict(rows, orient="index")


# Outdoor temperature bands (label, from, to; from inclusive) for comparing like with like: the same kind of day
# in two periods. Above the heating limit the pump hardly heats, so those days are left out.
OUTDOOR_BANDS: tuple[tuple[str, float, float], ...] = (
    ("onder −2 °C", float("-inf"), -2.0),
    ("−2 tot 2 °C", -2.0, 2.0),
    ("2 tot 6 °C", 2.0, 6.0),
    ("6 tot 10 °C", 6.0, 10.0),
    ("10 tot 15 °C", 10.0, HEATING_SEASON_MAX),
)


def log_cop(days: pd.DataFrame) -> float:
    """Heat over electricity (compressor plus additional heat) from the pump's own energy log: an estimate, no heat
    meter. NaN without the log."""
    if "log_heat_kwh" not in days or "log_kwh" not in days:
        return float("nan")
    d = days[["log_heat_kwh", "log_kwh"]].dropna()
    used = d["log_kwh"] + (days.loc[d.index, "log_aux_kwh"].fillna(0) if "log_aux_kwh" in days else 0)
    return _per(float(d["log_heat_kwh"].sum()), float(used.sum()))


def per_band(
    days: pd.DataFrame,
    base: float = DEGREE_DAY_BASE,
    aux_step_kw: float | None = None,
    bands: tuple[tuple[str, float, float], ...] = OUTDOOR_BANDS,
) -> pd.DataFrame:
    """``period_figures`` (plus ``log_cop``) per outdoor temperature band, over complete days. One row per band,
    in the order of ``bands``, also for a band without days (``days`` 0, the rest NaN)."""
    days = complete_days(days)
    outdoor = days["outdoor_mean"] if "outdoor_mean" in days else pd.Series(float("nan"), index=days.index)
    rows = {}
    for label, lo, hi in bands:
        group = days[(outdoor >= lo) & (outdoor < hi)]
        row = period_figures(group, base, aux_step_kw)
        row["log_cop"] = log_cop(group)
        rows[label] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def band_change(
    now: pd.DataFrame, before: pd.DataFrame, absolute: tuple[str, ...] = ("lift", "supply_heating_mean"), min_days=2
) -> pd.DataFrame:
    """Per band and figure how ``now`` differs from ``before`` (both ``per_band``): relative (+0.1 is 10% more), or
    the difference itself for the ``absolute`` figures (temperatures, in K). NaN where either period has fewer than
    ``min_days`` days in the band: too few to compare."""
    keys = [k for k in now.columns if k in before.columns and k != "days"]
    enough = (now["days"] >= min_days) & (before["days"] >= min_days)
    out = pd.DataFrame(index=now.index)
    for key in keys:
        if key in absolute:
            out[key] = now[key] - before[key]
        else:
            out[key] = (now[key] - before[key]) / before[key].abs().where(before[key] != 0)
    return out.where(enough, float("nan"))


def before_after(
    days: pd.DataFrame,
    at: pd.Timestamp,
    n_days: int = 7,
    min_coverage: float = 0.9,
    base: float = DEGREE_DAY_BASE,
    aux_step_kw: float | None = None,
) -> pd.DataFrame:
    """Figures of the ``n_days`` whole days before the day of ``at`` against the ``n_days`` after it.

    The day of the change itself is left out (half old, half new), and so are days with gaps in the data.
    Rows: figures (``period_figures`` keys); columns: before, after, change (after - before)."""
    day = at.normalize()
    usable = complete_days(days, min_coverage)
    before = usable[(usable.index < day) & (usable.index >= day - pd.DateOffset(days=n_days))]
    after = usable[(usable.index > day) & (usable.index <= day + pd.DateOffset(days=n_days))]
    out = pd.DataFrame(
        {"before": period_figures(before, base, aux_step_kw), "after": period_figures(after, base, aux_step_kw)}
    )
    out["change"] = out["after"] - out["before"]
    return out


def energy_signature(
    outdoor: pd.Series, per_day: pd.Series, max_outdoor: float = HEATING_SEASON_MAX, min_days: int = 7
) -> tuple[float, float] | None:
    """(slope, value at ``max_outdoor``) of a straight line through a daily figure (kWh, hours) against the mean
    outdoor temperature, over heating days only. The slope is negative: how much more per day for every degree
    colder. The value at the heating limit is what is left without heating (hot water, standby).
    None with fewer than ``min_days`` days or too small a spread of temperatures."""
    d = pd.DataFrame({"x": outdoor, "y": per_day}).dropna()
    d = d[d["x"] <= max_outdoor]
    if len(d) < min_days or d["x"].max() - d["x"].min() < 4.0:
        return None
    slope, intercept = np.polyfit(d["x"], d["y"], 1)
    return float(slope), float(slope * max_outdoor + intercept)


def signature_value(
    fit: tuple[float, float], outdoor: pd.Series | float, max_outdoor: float = HEATING_SEASON_MAX
) -> pd.Series | float:
    """What a signature line (``energy_signature``) gives at a mean outdoor temperature: flat at the value at the
    heating limit above it (no heating, hot water and standby only) and never below zero."""
    slope, at_limit = fit
    if isinstance(outdoor, pd.Series):
        return (at_limit + slope * (outdoor.clip(upper=max_outdoor) - max_outdoor)).clip(lower=0)
    return max(at_limit + slope * (min(outdoor, max_outdoor) - max_outdoor), 0.0)


EXTRAPOLATE_K = 2.0  # a day this much colder (or warmer) than every reference heating day lies outside the line


def weather_expected(
    reference: pd.DataFrame,
    current: pd.DataFrame,
    key: str = "kwh",
    max_outdoor: float = HEATING_SEASON_MAX,
    min_days: int = 7,
) -> dict[str, float] | None:
    """What ``current`` would have used of ``key`` (kWh, compressor hours) had the installation behaved as in
    ``reference``, given the weather of each current day: the energy signature of the reference days, read off
    at the current days' outdoor temperatures. Fairer than per degree day, because hot water and standby are a
    fixed part of the line instead of being divided by the cold.

    Both frames are day summaries (``heatzie.daily`` keys) and should be complete days only. None when the
    reference has no line (too few heating days or too small a spread) or the current days lack the figures.
    ``outside`` counts current heating days colder or warmer than every reference heating day by ``EXTRAPOLATE_K``:
    there the line is extended, not measured."""
    if not {"outdoor_mean", key} <= set(reference.columns) or not {"outdoor_mean", key} <= set(current.columns):
        return None
    fit = energy_signature(reference["outdoor_mean"], reference[key], max_outdoor, min_days)
    if fit is None:
        return None
    d = current[["outdoor_mean", key]].dropna()
    if d.empty:
        return None
    expected = float(signature_value(fit, d["outdoor_mean"], max_outdoor).sum())
    actual = float(d[key].sum())
    ref_x = reference["outdoor_mean"].dropna()
    ref_x = ref_x[ref_x <= max_outdoor]
    x = d["outdoor_mean"]
    # Above the heating limit the line is flat by design; only heating days beyond the reference count.
    outside = int(((x < ref_x.min() - EXTRAPOLATE_K) | ((x > ref_x.max() + EXTRAPOLATE_K) & (x < max_outdoor))).sum())
    return {
        "days": float(len(d)),
        "actual": actual,
        "expected": expected,
        "change": actual / expected - 1 if expected > 0 else float("nan"),
        "slope": fit[0],
        "at_limit": fit[1],
        "reference_days": float(len(reference[[key, "outdoor_mean"]].dropna())),
        "outside": float(outside),
    }


# --- seasons and months ----------------------------------------------------------------------------------------------

SEASON_START_MONTH = 7  # a season runs from 1 July to 30 June: one whole heating season with the summer before it


def season_start(day: pd.Timestamp) -> pd.Timestamp:
    """Local midnight of 1 July on or before ``day``."""
    year = day.year if day.month >= SEASON_START_MONTH else day.year - 1
    return pd.Timestamp(year=year, month=SEASON_START_MONTH, day=1, tz=day.tz)


def season_label(start: pd.Timestamp) -> str:
    return f"{start.year}/{start.year + 1}"


def per_month(days: pd.DataFrame, base: float = DEGREE_DAY_BASE, aux_step_kw: float | None = None) -> pd.DataFrame:
    """``period_figures`` per calendar month over complete days, plus totals (kWh, degree days, hours, counts).
    Indexed by the first day of the month."""
    days = complete_days(days)
    if days.empty:
        return pd.DataFrame()
    first = pd.DatetimeIndex([d.replace(day=1) for d in days.index])  # local midnight, DST-safe
    rows = {}
    for month, group in days.groupby(first):
        row = period_figures(group, base, aux_step_kw)
        for key in ("kwh", "kwh_dhw", "compressor_h", "aux_h", "starts", "defrosts", "dhw_charges"):
            row[key] = float(group[key].sum(min_count=1)) if key in group else float("nan")
        rows[month] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def totals(days: pd.DataFrame, base: float = DEGREE_DAY_BASE, aux_step_kw: float | None = None) -> dict[str, float]:
    """``period_figures`` over complete days plus the sums a season report needs."""
    days = complete_days(days)
    out = period_figures(days, base, aux_step_kw)
    for key in ("kwh", "kwh_dhw", "compressor_h", "aux_h", "starts", "defrosts", "dhw_charges"):
        out[key] = float(days[key].sum(min_count=1)) if key in days else float("nan")
    out["aux_kwh"] = (
        float(days["aux_step_h"].sum(min_count=1)) * aux_step_kw
        if aux_step_kw and "aux_step_h" in days
        else float("nan")
    )
    return out


# --- season to date ---------------------------------------------------------------------------------------------------


def season_to_date(days: pd.DataFrame, key: str = "kwh", base: float = DEGREE_DAY_BASE) -> pd.DataFrame:
    """Running totals of ``key`` (kWh, compressor hours) and of degree days over the complete days of one season,
    in date order: ``degree_days`` and ``value`` per day, summed up to and including it. Plotting one against the
    other compares seasons at the same amount of cold rather than on the same date, and days with gaps drop out
    of both sums alike."""
    days = complete_days(days)
    if days.empty or not {"outdoor_mean", key} <= set(days.columns):
        return pd.DataFrame(columns=["degree_days", "value"])
    d = days[["outdoor_mean", key]].dropna().sort_index()
    return pd.DataFrame(
        {"degree_days": degree_days(d["outdoor_mean"], base).cumsum(), "value": d[key].cumsum()}, index=d.index
    )


def at_degree_days(running: pd.DataFrame, degree_days_: float) -> float:
    """What a season (``season_to_date``) had used when its degree days reached ``degree_days_``, interpolated
    between days. NaN when that season never got that cold."""
    if running.empty or degree_days_ > running["degree_days"].iloc[-1]:
        return float("nan")
    if degree_days_ <= 0:
        return 0.0
    x = np.concatenate([[0.0], running["degree_days"].to_numpy()])
    y = np.concatenate([[0.0], running["value"].to_numpy()])
    # Summer days add to the value without degree days, so x has flat stretches: take the first day the sum was
    # reached and interpolate within it (x[i - 1] < degree_days_ <= x[i]).
    i = int(np.searchsorted(x, degree_days_, side="left"))
    share = (degree_days_ - x[i - 1]) / (x[i] - x[i - 1])
    return float(y[i - 1] + share * (y[i] - y[i - 1]))


MIN_FORECAST_SHARE = 0.8  # last season must have measured this share of the days still to come for a forecast


def season_forecast(
    season: pd.DataFrame,
    previous: pd.DataFrame,
    today: pd.Timestamp,
    key: str = "kwh",
    max_outdoor: float = HEATING_SEASON_MAX,
) -> dict[str, float] | None:
    """An estimate of the whole season's ``key``: what this season used so far (complete days), plus the rest of
    the season from this season's energy signature read off at last season's weather on the days still to come
    (``today`` up to 30 June). Days without a measurement this season count as missing, not as zero: ``missing``
    says how many. None without a line for this season or with too few measured days last season to stand for the
    weather to come."""
    done = complete_days(season)
    rest_end = season_start(today) + pd.DateOffset(years=1)
    if not {"outdoor_mean", key} <= set(done.columns):
        return None
    fit = energy_signature(done["outdoor_mean"], done[key], max_outdoor)
    if fit is None:
        return None
    slope, at_limit = fit
    rest_days = (rest_end - today).days
    weather = complete_days(previous)
    if "outdoor_mean" not in weather:
        return None
    lo, hi = today - pd.DateOffset(years=1), rest_end - pd.DateOffset(years=1)
    outdoor = weather.loc[(weather.index >= lo) & (weather.index < hi), "outdoor_mean"].dropna()
    if rest_days > 0 and len(outdoor) < MIN_FORECAST_SHARE * rest_days:
        return None
    per_day = (at_limit + slope * (outdoor.clip(upper=max_outdoor) - max_outdoor)).clip(lower=0)
    rest = float(per_day.mean()) * rest_days if rest_days > 0 else 0.0
    so_far = float(done[key].sum())
    elapsed = (today - season_start(today)).days
    return {
        "so_far": so_far,
        "rest": rest,
        "total": so_far + rest,
        "rest_days": float(rest_days),
        "missing": float(max(elapsed - len(done[key].dropna()), 0)),
    }

"""Events: compressor runs, hot water charges and estimated defrosts, with a summary each.

Raw samples are kept for a week and then averaged into 5-minute buckets, which
wipes out short runs and the exact start and end of a charge. So the collector
detects these events in the raw samples every hour and stores one row per
finished event (``Store.save_events``); the UI combines those stored rows with
events it detects itself in the raw samples that are still there.

Everything here is pure pandas, shared by the collector and the UI.
"""

from __future__ import annotations

import pandas as pd

from heatzie import analysis as a

COMPRESSOR_RUN = "compressor_run"
DHW_CHARGE = "dhw_charge"
DEFROST_ESTIMATE = "defrost_estimate"

PRIO_HOT_WATER = 20  # NIBE priority value for hot water

# Sampled roles each kind needs; the first one is required.
ROLES: dict[str, tuple[str, ...]] = {
    COMPRESSOR_RUN: ("compressor_hz", "electric_power", "outdoor_temp", "meter_power", "compressor_starts"),
    DHW_CHARGE: ("dhw_top", "dhw_charge", "compressor_hz", "electric_power", "meter_power"),
    DEFROST_ESTIMATE: ("compressor_hz", "supply_temp", "return_temp"),
}
# Logged states (change log) each kind uses.
STATES: dict[str, tuple[str, ...]] = {
    COMPRESSOR_RUN: ("priority",),
    DHW_CHARGE: ("priority", "aux_heater"),
    DEFROST_ESTIMATE: (),
}
COLUMNS: dict[str, tuple[str, ...]] = {
    COMPRESSOR_RUN: ("minutes", "max_hz", "mean_hz", "outdoor", "kwh", "dhw"),
    DHW_CHARGE: (
        "minutes",
        "charge_start",
        "charge_end",
        "charge_max",
        "top_start",
        "top_end",
        "max_hz",
        "kwh",
        "aux_minutes",
    ),
    DEFROST_ESTIMATE: ("minutes",),
}


def empty(kind: str, tz=None) -> pd.DataFrame:
    dtype = f"datetime64[ns, {tz}]" if tz is not None else "datetime64[ns, UTC]"
    return pd.DataFrame(
        {
            "start": pd.Series(dtype=dtype),
            "end": pd.Series(dtype=dtype),
            **{col: pd.Series(dtype=float) for col in COLUMNS[kind]},
        }
    )


def _minutes(spans: pd.DataFrame) -> pd.Series:
    return (spans["end"] - spans["start"]).dt.total_seconds() / 60


def _sum_measured(values: pd.Series) -> float:
    """Sum, but NaN when nothing was measured (no power readings during the span), not 0."""
    return values.sum(min_count=1)


def _with_kwh(df: pd.DataFrame, max_gap_s: float) -> pd.DataFrame:
    """Adds ``_kwh`` per sample, from the external kWh meter's power when there is one, else the pump's."""
    for role in ("meter_power", "electric_power"):
        if role in df and df[role].notna().any():
            return df.assign(_kwh=a.energy_kwh(df[role], max_gap_s))
    return df


def _join_across_gaps(spans: pd.DataFrame, hz: pd.Series, starts: pd.Series) -> pd.DataFrame:
    """Join runs that a gap in the data split (a collector restart, say) while the compressor kept running.

    Two runs are one when no sample between them shows the compressor off and the pump's start counter did not
    go up across the gap. Without a counter on both sides a gap still ends a run: it may hide a stop."""
    if len(spans) < 2 or starts.empty:
        return spans
    off = hz.index[hz <= 0]
    joined = [list(spans.iloc[0])]
    for start, end in spans.iloc[1:].itertuples(index=False):
        prev_start, prev_end = joined[-1]
        before = starts[(starts.index >= prev_start) & (starts.index < prev_end)]
        after = starts[(starts.index >= start) & (starts.index < end)]
        stopped = ((off > prev_start) & (off < start)).any()
        if not stopped and len(before) and len(after) and after.iloc[0] == before.iloc[-1]:
            joined[-1][1] = end
        else:
            joined.append([start, end])
    return pd.DataFrame(joined, columns=["start", "end"]).astype(spans.dtypes.to_dict())


def compressor_runs(df: pd.DataFrame, hw_spans: pd.DataFrame | None, max_gap_s: float) -> pd.DataFrame:
    """One row per compressor run (frequency above 0).

    ``dhw`` is the share of the run spent on hot water (0..1), from the
    priority log; NaN without one."""
    if "compressor_hz" not in df or df["compressor_hz"].dropna().empty:
        return empty(COMPRESSOR_RUN)
    hz = df["compressor_hz"].dropna()
    spans = a.runs(hz > 0, max_gap_s)
    if spans.empty:
        return empty(COMPRESSOR_RUN, hz.index.tz)
    if "compressor_starts" in df:
        spans = _join_across_gaps(spans, hz, df["compressor_starts"].dropna())
    stats = a.per_span(
        _with_kwh(df, max_gap_s),
        spans,
        {
            "max_hz": ("compressor_hz", "max"),
            "mean_hz": ("compressor_hz", "mean"),
            "outdoor": ("outdoor_temp", "mean"),
            "kwh": ("_kwh", "sum"),
        },
    )
    out = pd.concat([spans, stats], axis=1)
    out["minutes"] = _minutes(spans)
    if hw_spans is not None:
        out["dhw"] = [
            a._overlap_minutes(hw_spans, start, end) / minutes if minutes > 0 else 0.0
            for start, end, minutes in out[["start", "end", "minutes"]].itertuples(index=False)
        ]
    else:
        out["dhw"] = float("nan")
    return out[["start", "end", *COLUMNS[COMPRESSOR_RUN]]]


def dhw_charges(
    df: pd.DataFrame, hw_spans: pd.DataFrame, aux_spans: pd.DataFrame | None, max_gap_s: float
) -> pd.DataFrame:
    """One row per hot water charge (priority hot water), with the boiler temperature before and after.

    The pump starts and stops a charge on the charge sensor (BT6, low in the boiler), so its first and last
    reading are the temperatures before and after. Boiler top (BT7) sits in the hot layer and hardly moves while
    charging; it is kept for reference only."""
    if hw_spans.empty:
        return empty(DHW_CHARGE, hw_spans["start"].dt.tz if len(hw_spans) else None)
    spans = hw_spans[["start", "end"]].reset_index(drop=True)
    stats = a.per_span(
        _with_kwh(df, max_gap_s),
        spans,
        {
            "charge_start": ("dhw_charge", "first"),
            "charge_end": ("dhw_charge", "last"),
            "charge_max": ("dhw_charge", "max"),
            "top_start": ("dhw_top", "first"),
            "top_end": ("dhw_top", "last"),
            "max_hz": ("compressor_hz", "max"),
            "kwh": ("_kwh", _sum_measured),
        },
    )
    out = pd.concat([spans, stats], axis=1)
    out["minutes"] = _minutes(spans)
    out["aux_minutes"] = (
        [a._overlap_minutes(aux_spans, s, e) for s, e in spans.itertuples(index=False)]
        if aux_spans is not None
        else float("nan")
    )
    return out[["start", "end", *COLUMNS[DHW_CHARGE]]]


def defrost_estimates(df: pd.DataFrame, max_gap_s: float) -> pd.DataFrame:
    spans = a.estimate_defrosts(df, max_gap_s)
    if spans.empty:
        return empty(DEFROST_ESTIMATE, df.index.tz if isinstance(df.index, pd.DatetimeIndex) else None)
    return spans.assign(minutes=_minutes(spans))[["start", "end", *COLUMNS[DEFROST_ESTIMATE]]]


def state_spans(changes: pd.Series, start: pd.Timestamp, end: pd.Timestamp, predicate) -> pd.DataFrame:
    return a.where(a.intervals_from_changes(changes, start, end), predicate)


def detect(
    kind: str,
    df: pd.DataFrame,
    states: dict[str, pd.Series],
    start: pd.Timestamp,
    end: pd.Timestamp,
    max_gap_s: float,
) -> pd.DataFrame:
    """Events of ``kind`` in the samples ``df`` (columns per role) and logged ``states`` (change series per role)."""
    hw = state_spans(states["priority"], start, end, lambda v: v == PRIO_HOT_WATER) if "priority" in states else None
    if kind == COMPRESSOR_RUN:
        return compressor_runs(df, hw, max_gap_s)
    if kind == DHW_CHARGE:
        if hw is None:
            return empty(kind, start.tz)
        aux = state_spans(states["aux_heater"], start, end, lambda v: v > 0) if "aux_heater" in states else None
        return dhw_charges(df, hw, aux, max_gap_s)
    if kind == DEFROST_ESTIMATE:
        return defrost_estimates(df, max_gap_s)
    raise ValueError(f"unknown event kind {kind!r}")


def finished(events: pd.DataFrame, first: pd.Timestamp, last: pd.Timestamp, max_gap_s: float) -> pd.DataFrame:
    """Events that lie wholly inside the data: not cut off by its start, and over before its end."""
    if events.empty:
        return events
    margin = pd.Timedelta(seconds=max_gap_s)
    return events[(events["start"] > first + margin) & (events["end"] < last - margin)]


def to_rows(events: pd.DataFrame) -> list[tuple[int, int, dict[str, float | None]]]:
    """Events as (start, end, summary) rows for the store: epoch seconds and JSON-safe numbers."""
    rows = []
    summary_cols = [c for c in events.columns if c not in ("start", "end")]
    for rec in events.to_dict("records"):
        summary = {k: (None if pd.isna(rec[k]) else round(float(rec[k]), 3)) for k in summary_cols}
        rows.append((int(rec["start"].timestamp()), int(rec["end"].timestamp()), summary))
    return rows


def from_rows(kind: str, rows: list[tuple[int, int, dict]], tz) -> pd.DataFrame:
    """Stored rows back into an events frame in time zone ``tz``."""
    if not rows:
        return empty(kind, tz)
    df = pd.DataFrame([{"start": s, "end": e, **d} for s, e, d in rows])
    for col in ("start", "end"):
        df[col] = pd.to_datetime(df[col], unit="s", utc=True).dt.tz_convert(tz)
    for col in COLUMNS[kind]:
        df[col] = pd.to_numeric(df.get(col), errors="coerce") if col in df else float("nan")
    return df[["start", "end", *COLUMNS[kind]]]

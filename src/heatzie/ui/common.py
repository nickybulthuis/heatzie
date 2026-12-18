"""Shared UI plumbing: cached resources, role lookup, formatting and chart defaults.

Pages ask for roles, never addresses. ``Data.reg(role)`` picks the first
register with that role that answered the probe.
"""

from __future__ import annotations

import html
import textwrap
import time
from collections.abc import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from heatzie import analysis, daily
from heatzie import events as ev
from heatzie.config import Settings
from heatzie.db.store import ProbeRow, Store
from heatzie.profiles.export import sensor_code
from heatzie.profiles.model import MergedProfile, Register
from heatzie.profiles.roles import ROLES
from heatzie.ui.glossary import HELP
from heatzie.ui.schematic import DEFROST

USABLE = ("found", "missing", "error")  # "not_found" means the device rejected the register

COLORS = {
    "supply": "#d9480f",
    "target": "#868e96",
    "return": "#1971c2",
    "outdoor": "#2f9e44",
    "dhw": "#c2255c",
    "dhw2": "#f783ac",
    "dm": "#5f3dc4",
    "hz": "#e67700",
    "aux": "#e03131",
    "power": "#0c8599",
    "defrost": DEFROST,
}

PERIODS = {
    "6 uur": 6 * 3600,
    "24 uur": 24 * 3600,
    "7 dagen": 7 * 86400,
    "30 dagen": 30 * 86400,
    "1 jaar": 365 * 86400,
    "alles": 50 * 365 * 86400,
}


@st.cache_resource
def settings() -> Settings:
    return Settings.from_env()


@st.cache_resource
def store() -> Store:
    return Store(settings().db_path)


@st.cache_resource
def profile() -> MergedProfile:
    from heatzie.collector.service import load_profile  # adds example rooms in simulator mode

    return load_profile(settings())


def tz() -> ZoneInfo:
    return settings().tz


def refresh_s() -> float:
    return max(10.0, min(settings().poll_interval, 60.0))


def max_gap_s() -> float:
    """Longest step between samples that still counts as continuous (aggregates are 5 min)."""
    return analysis.max_gap_s(settings().poll_interval)


def nl(value: float, digits: int = 1, sign: bool = False) -> str:
    """A number with a Dutch decimal comma; only the number, so surrounding text keeps its dots."""
    return f"{value:{'+' if sign else ''}.{digits}f}".replace(".", ",")


def decimals(reg: Register) -> int:
    if reg.is_mqtt:  # sensors send decimals as they are (20.8 °C); show one
        return 1
    return 0 if reg.factor <= 1 else len(str(int(reg.factor))) - 1


def fmt(value: float | None, reg: Register | None, unit: bool = True) -> str:
    if value is None or reg is None or pd.isna(value):
        return "–"
    if reg.enum is not None:
        return reg.enum.get(int(value), f"onbekend ({value:g})")
    text = f"{value:.{decimals(reg)}f}".replace(".", ",")
    return f"{text} {reg.unit}".strip() if unit else text


@dataclass
class Data:
    store: Store
    profile: MergedProfile
    probe: dict[str, ProbeRow]
    latest_values: dict[str, tuple[int, float | None]]

    @classmethod
    def load(cls) -> Data:
        s = store()
        return cls(s, profile(), {r.id: r for r in s.probe_results()}, s.latest())

    # --- lookup -------------------------------------------------------------

    def reg(self, role: str) -> Register | None:
        candidates = self.profile.by_role(role)
        if not self.probe:
            return candidates[0] if candidates else None
        ranked = [
            r for status in USABLE for r in candidates if r.id in self.probe and self.probe[r.id].status == status
        ]
        unprobed = [r for r in candidates if self._usable(r) and r.id not in self.probe]
        return (ranked or unprobed or [None])[0]

    def regs(self, role: str) -> list[Register]:
        """Every usable register with this role, in profile order (for roles several sensors share)."""
        candidates = self.profile.by_role(role)
        if not self.probe:
            return candidates
        return [r for r in candidates if self._usable(r)]

    def regs_usable(self) -> list[Register]:
        """Every register that answered the probe (all of them before the first probe), in profile order."""
        if not self.probe:
            return list(self.profile.registers)
        return [r for r in self.profile.registers if self._usable(r)]

    def _usable(self, reg: Register) -> bool:
        """Answered the last probe; a room sensor added since (no heat pump, or renamed) counts until probed."""
        if reg.id in self.probe:
            return self.probe[reg.id].status in USABLE
        return reg.is_mqtt

    def rooms(self) -> dict[str, dict[str, Register]]:
        """Room name -> {"temp": register, "humidity": register}, in profile order (the first is the main room)."""
        rooms: dict[str, dict[str, Register]] = {}
        for kind, role in (("temp", "room_temp"), ("humidity", "room_humidity")):
            for reg in self.regs(role):
                name = reg.room or reg.device or reg.name
                rooms.setdefault(name, {}).setdefault(kind, reg)
        return rooms

    def reg_value(self, reg: Register) -> tuple[int | None, float | None]:
        """Time and value of the latest sample of one register."""
        return self.latest_values.get(reg.id, (None, None))

    def reg_series(self, regs: dict[str, Register], since: int, step: int | None = None) -> pd.DataFrame:
        """Like ``series``, for registers chosen by the caller; columns are the keys of ``regs``. With ``step``
        (seconds) the database averages the samples per step first (see ``Store.series``)."""
        if not regs:
            return pd.DataFrame()
        rows = self.store.series([r.id for r in regs.values()], since, step=step)
        if not rows:
            return pd.DataFrame(columns=list(regs), index=pd.DatetimeIndex([], tz=tz()), dtype=float)
        df = pd.DataFrame(rows, columns=["ts", "id", "value"]).pivot_table(
            index="ts", columns="id", values="value", aggfunc="mean"
        )
        df = df.rename(columns={r.id: name for name, r in regs.items()})
        df = df[[name for name in regs if name in df]]  # in the caller's order, not alphabetical
        df.index = pd.to_datetime(df.index, unit="s", utc=True).tz_convert(tz())
        return df.sort_index()

    def has(self, *roles: str) -> bool:
        return all(self.reg(r) is not None for r in roles)

    def missing(self, *roles: str) -> list[str]:
        return [ROLES.get(r, r) for r in roles if self.reg(r) is None]

    def code(self, role: str) -> str | None:
        """Sensor code as used on the pump and in forums (BT1, BT6, EB101-BT3), if the register has one."""
        reg = self.reg(role)
        return sensor_code(reg.name) if reg is not None else None

    def sensor(self, role: str, code: str) -> tuple[str, str] | None:
        """(full code, value text) of the usable register with this role and sensor code (BT25 matches
        BT25 and EB101-BT25), for roles several sensors at different places share; None when there is none."""
        for reg in self.regs(role):
            full = sensor_code(reg.name)
            if full and full.rsplit("-", 1)[-1] == code:
                return full, fmt(self.reg_value(reg)[1], reg)
        return None

    def label(self, role: str, text: str | None = None) -> str:
        """'Boiler boven (BT7)': a label with the sensor code of the register that provides the role."""
        text = text or ROLES.get(role, role)
        code = self.code(role)
        return f"{text} ({code})" if code else text

    def value(self, role: str) -> float | None:
        reg = self.reg(role)
        if reg is None:
            return None
        return self.latest_values.get(reg.id, (None, None))[1]

    def text(self, role: str, unit: bool = True) -> str:
        return fmt(self.value(role), self.reg(role), unit)

    # --- history --------------------------------------------------------------

    def series(self, roles: list[str], since: int, until: int | None = None) -> pd.DataFrame:
        """Columns per role (only roles that are available), local-time index."""
        regs = {role: r for role in roles if (r := self.reg(role)) is not None}
        if not regs:
            return pd.DataFrame()
        rows = self.store.series([r.id for r in regs.values()], since, until)
        if not rows:
            return pd.DataFrame(columns=list(regs), index=pd.DatetimeIndex([], tz=tz()), dtype=float)
        df = pd.DataFrame(rows, columns=["ts", "id", "value"])
        df = df.pivot_table(index="ts", columns="id", values="value", aggfunc="mean")
        df = df.rename(columns={r.id: role for role, r in regs.items()})
        df.index = pd.to_datetime(df.index, unit="s", utc=True).tz_convert(tz())
        return df.sort_index()

    def changes(self, role: str, since: int, until: int | None = None) -> pd.Series:
        reg = self.reg(role)
        if reg is None:
            return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz=tz()))
        rows = self.store.changes([reg.id], since, until)
        idx = pd.to_datetime([r[0] for r in rows], unit="s", utc=True).tz_convert(tz())
        return pd.Series([r[2] for r in rows], index=idx, dtype=float)

    def daily(self, since: int) -> pd.DataFrame:
        """Day summaries (``heatzie.daily``) from the day of ``since`` up to today, indexed by local midnight.

        Finished days come from the ``daily`` table; days after the last stored one (today, or every day when the
        collector has not summarised any yet) are summarised here from the samples."""
        zone = tz()
        start = pd.Timestamp(since, unit="s", tz="UTC").tz_convert(zone).normalize()
        now = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(zone)
        stored = daily.from_rows(self.store.daily(f"{start:%Y-%m-%d}"), zone)
        live_from = stored.index.max() + pd.DateOffset(days=1) if not stored.empty else start
        if live_from > now:
            return stored
        live_since = int(live_from.timestamp())
        df = self.series([r for r in daily.SAMPLED if self.has(r)], live_since)
        states = {r: self.changes(r, live_since) for r in daily.STATES if self.has(r)}
        live = daily.summarize(df, states, live_from, now, max_gap_s())
        if stored.empty:
            return live
        return pd.concat([stored, live]) if not live.empty else stored

    def setting_changes(self, since: int, roles: tuple[str, ...] | None = None) -> pd.DataFrame:
        """Every change of a setting since ``since``, oldest first.

        Columns time, id, role, name, before and after (values), before_text and after_text (formatted) and text
        ("Stooklijn 6 → 7"). The first value ever logged is no change and is left out. ``roles`` limits it to
        settings with those roles."""
        regs = [r for r in self.regs_usable() if r.is_setting and (roles is None or r.role in roles)]
        rows = self.store.changes([r.id for r in regs], since) if regs else []
        by_id = {r.id: r for r in regs}
        out = []
        last: dict[str, float | None] = {}
        for ts, rid, value in rows:
            if rid in last and last[rid] != value:
                reg = by_id[rid]
                label = ROLES.get(reg.role, reg.name) if reg.role else reg.name
                before, after = fmt(last[rid], reg), fmt(value, reg)
                out.append((ts, rid, reg.role, label, last[rid], value, before, after, f"{label} {before} → {after}"))
            last[rid] = value
        df = pd.DataFrame(
            out, columns=["time", "id", "role", "name", "before", "after", "before_text", "after_text", "text"]
        )
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert(tz())
        return df[df["time"] >= pd.Timestamp(since, unit="s", tz="UTC")].reset_index(drop=True)

    def notes(self, since: int) -> pd.DataFrame:
        """The user's logbook since ``since``: columns id, time, text."""
        df = pd.DataFrame(self.store.notes(since), columns=["id", "time", "text"])
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert(tz())
        return df

    def marks(self, since: int, roles: tuple[str, ...] | None = None) -> pd.DataFrame:
        """Moments to mark in a time chart: setting changes (limited to ``roles``) and logbook notes.
        Columns time, text, kind ('setting' or 'note')."""
        settings_ = self.setting_changes(since, roles).assign(kind="setting")[["time", "text", "kind"]]
        notes = self.notes(since).assign(kind="note")[["time", "text", "kind"]]
        parts = [p for p in (settings_, notes) if not p.empty]
        if not parts:
            return settings_
        return pd.concat(parts).sort_values("time").reset_index(drop=True)

    def events(self, kind: str, since: int) -> pd.DataFrame:
        """Events of ``kind`` starting since ``since``: detected in the raw samples where those still exist,
        stored by the collector before that."""
        gap = max_gap_s()
        oldest = self.store.oldest_raw()
        boundary = int(time.time()) + 1 if oldest is None else oldest + int(gap)
        parts = []
        if since < boundary:
            parts.append(ev.from_rows(kind, self.store.events(kind, since, boundary), tz()))
        if oldest is not None:
            live_since = max(since, oldest)
            roles = [r for r in ev.ROLES[kind] if self.has(r)]
            df = self.series(roles, live_since) if roles else pd.DataFrame()
            if df.empty:
                df = pd.DataFrame(index=pd.DatetimeIndex([], tz=tz()))
            start = pd.Timestamp(live_since, unit="s", tz="UTC").tz_convert(tz())
            end = pd.Timestamp(time.time(), unit="s", tz="UTC").tz_convert(tz())
            states = {r: self.changes(r, live_since) for r in ev.STATES[kind] if self.has(r)}
            live = ev.detect(kind, df, states, start, end, gap)
            if since < boundary:
                live = live[live["start"] >= pd.Timestamp(boundary, unit="s", tz="UTC")]
            parts.append(live)
        parts = [p for p in parts if not p.empty]
        if not parts:
            return ev.empty(kind, tz())
        return pd.concat(parts, ignore_index=True).sort_values("start").reset_index(drop=True)


# --- widgets ----------------------------------------------------------------------


def period_picker(key: str, options: list[str], default: str) -> tuple[str, int, pd.Timestamp, pd.Timestamp]:
    choice = st.segmented_control("Periode", options, default=default, key=key, label_visibility="collapsed")
    choice = choice or default
    now = time.time()
    since = int(now - PERIODS[choice])
    return (
        choice,
        since,
        pd.Timestamp(since, unit="s", tz="UTC").tz_convert(tz()),
        pd.Timestamp(now, unit="s", tz="UTC").tz_convert(tz()),
    )


def collector_status() -> bool:
    """One line about the data source; a warning when the collector seems to have stopped.

    Returns False when no heat pump is configured yet (the page then has nothing to show)."""
    meta = store().meta()
    if meta.get("status") == "not configured" or not settings().configured:
        st.warning("Er is nog geen warmtepomp ingesteld.", icon=":material/settings:")
        from heatzie.ui.pages import link  # late: pages imports the views, which import this module

        link("instellingen", "Verbinding instellen", ":material/arrow_forward:")
        return False
    last = meta.get("last_poll")
    if not isinstance(last, (int, float)):
        st.warning("Nog geen metingen. Draait de collector?")
        return True
    age = time.time() - last
    source = "simulator" if meta.get("source") == "simulator" else "warmtepomp"
    when = pd.Timestamp(last, unit="s", tz="UTC").tz_convert(tz()).strftime("%H:%M:%S")
    if age > 5 * settings().poll_interval:
        st.warning(f"Laatste meting om {when} ({int(age // 60)} min geleden). Status: {meta.get('status', '?')}")
    else:
        st.caption(f"Bron: {source} · laatste meting {when}")
    return True


def missing_note(data: Data, *roles: str) -> None:
    missing = data.missing(*roles)
    if missing:
        st.caption("Niet beschikbaar bij deze pomp: " + ", ".join(missing))


def layout(fig: go.Figure, height: int = 380, **kw) -> go.Figure:
    title = kw.pop("title", None)
    settings_ = dict(
        height=height,
        # Title on top, legend centred below the chart (below the x axis labels).
        margin=dict(l=10, r=10, t=45 if title else 15, b=10),
        legend=dict(orientation="h", yanchor="top", y=-0.18, x=0.5, xanchor="center"),
        hovermode="x unified",
        # Plotly cuts trace names in the tooltip after 15 characters ("Persgas (EB1..."); show them whole.
        hoverlabel=dict(namelength=-1),
    )
    if title:
        settings_["title"] = dict(text=title, x=0, xanchor="left", y=0.98, yref="container", yanchor="top")
    fig.update_layout(**{**settings_, **kw})
    return fig


def span_range(values: pd.DataFrame | pd.Series, span: float) -> list[float] | None:
    """A y range of at least ``span`` around the middle of the data, or None to keep autorange.

    Keeps a chart with little variation (one room moving 0.5 K) from blowing every sensor step up into a jump;
    data that already spans more gets the normal autorange."""
    v = pd.DataFrame(values).to_numpy(dtype=float).ravel()
    v = v[~pd.isna(v)]
    if v.size == 0:
        return None
    low, high = float(v.min()), float(v.max())
    if high - low >= span:
        return None
    mid = (low + high) / 2
    return [mid - span / 2, mid + span / 2]


def hline(fig: go.Figure, y: float | None, text: str, color: str = "#868e96", **kw) -> None:
    if y is None or pd.isna(y):
        return
    fig.add_hline(
        y=y,
        line=dict(color=color, dash="dot", width=1),
        annotation_text=text,
        annotation_position="top left",
        annotation_font_color=color,
        **kw,
    )


def shade(fig: go.Figure, spans: pd.DataFrame, color: str, label: str, opacity: float = 0.12, **kw) -> None:
    """Shade time spans (start/end columns) in the background of a chart, with a legend entry."""
    if spans.empty:
        return
    for start, end in spans[["start", "end"]].itertuples(index=False):
        fig.add_vrect(x0=start, x1=end, fillcolor=color, opacity=opacity, line_width=0, layer="below", **kw)
    # Invisible trace so the shading shows up in the legend.
    fig.add_trace(
        go.Scatter(
            x=[spans["start"].iloc[0]],
            y=[None],
            mode="markers",
            name=label,
            hoverinfo="skip",
            marker=dict(symbol="square", size=12, color=color, opacity=min(1.0, opacity * 4)),
        )
    )


def euro(value: float, digits: int = 2) -> str:
    """'€ 1,23'."""
    return f"€ {nl(value, digits)}"


def weather_key(days: pd.DataFrame) -> str | None:
    """The day figure to hold against the weather: electricity when measured, else compressor hours."""
    for key in ("kwh", "compressor_h"):
        if key in days and days[key].notna().any():
            return key
    return None


def weather_metric(result: dict[str, float] | None, key: str, against: str, help: str | None = None) -> bool:
    """A tile with what the days used against what the weather would have asked (``analysis.weather_expected``),
    with beside it a caption on how far to trust it. ``against`` names the reference ("de 8 weken ervoor"). False when
    there is nothing to show."""
    if not result or pd.isna(result.get("change")):
        return False
    unit, digits = ("kWh", 0) if key == "kwh" else ("uur", 1)
    pct = round(result["change"] * 100)
    tile, note = st.columns([1, 2], vertical_alignment="center")
    tile.metric(
        "Verbruik tegen het weer" if key == "kwh" else "Looptijd tegen het weer",
        f"{nl(result['actual'], digits)} {unit}",
        delta=f"{pct:+d}% t.o.v. verwacht ({nl(result['expected'], digits)} {unit})" if pct else "gelijk aan verwacht",
        delta_color="inverse",
        help=help or HELP["weather_expected"],
        border=True,
    )
    days = int(result["days"])
    text = (
        f"Verwacht bij het weer van deze {days} {'dag' if days == 1 else 'dagen'}, als de installatie liep zoals "
        f"{against} ({int(result['reference_days'])} volledige dagen; elke graad kouder kostte toen "
        f"{nl(-result['slope'], 2)} {unit} per dag extra)."
    )
    if result["outside"]:
        n = int(result["outside"])
        text += (
            f" Let op: {n} {'dag lag' if n == 1 else 'dagen lagen'} buiten de temperaturen van toen; daar is de lijn "
            "doorgetrokken en zegt de verwachting minder."
        )
    note.caption(text)
    return True


def coverage_opacity(coverage: pd.Series | None) -> list[float] | float:
    """Bar opacity per day: days with gaps in the data (below ``daily.COMPLETE``) are drawn faint."""
    if coverage is None:
        return 1.0
    return [1.0 if v >= daily.COMPLETE else 0.35 for v in coverage.fillna(0.0)]


def coverage_note(coverage: pd.Series | None) -> None:
    """A caption naming the finished days with gaps in the data, if there are any."""
    if coverage is None or len(coverage) < 2:
        return
    gaps = coverage.iloc[:-1][coverage.iloc[:-1] < daily.COMPLETE]  # today is never complete yet
    if gaps.empty:
        return
    days = ", ".join(f"{DAYS_NL[d.weekday()]} {d:%d-%m} ({v * 100:.0f}%)" for d, v in gaps.items())
    st.caption(
        f"Dagen met gaten in de metingen staan licht gekleurd en tellen niet mee in totalen en vergelijkingen: {days}."
    )


MARK_COLORS = {"setting": "#7048e8", "note": "#495057"}


def in_bins(
    starts: pd.DatetimeIndex, labels: list[str], length: pd.DateOffset | pd.Timedelta
) -> Callable[[pd.Timestamp], str | None]:
    """A mapper for ``mark`` on a chart with one bar per period (day, week, month): a time goes to the label of
    the period it falls in, or None outside every period. ``starts`` are the periods' first moments, sorted."""
    starts = pd.DatetimeIndex(starts)

    def find(t: pd.Timestamp) -> str | None:
        i = int(starts.searchsorted(t, side="right")) - 1
        if i < 0 or t >= starts[i] + length:
            return None
        return labels[i]

    return find


def on_days(index: pd.DatetimeIndex, labels: list[str] | None = None) -> Callable[[pd.Timestamp], str | None]:
    """``in_bins`` for a chart with one bar per day, labelled with ``day_labels`` unless ``labels`` are given."""
    return in_bins(index, day_labels(index) if labels is None else labels, pd.DateOffset(days=1))


MARK_FONT_PX = 10
MARK_NAME = "heatzie-mark"
MARK_HOVER_CHARS = 32
MARK_MIN_CHARS = 8


def mark_label(text: str, chars: int) -> str:
    """``text`` cut to ``chars`` characters with an ellipsis, so a vertical label fits the chart's height."""
    chars = max(MARK_MIN_CHARS, chars)
    return text if len(text) <= chars else text[: chars - 1].rstrip() + "…"


def mark(
    fig: go.Figure,
    marks: pd.DataFrame | None,
    x: Callable[[pd.Timestamp], object] | None = None,
    start: pd.Timestamp | float | None = None,
    end: pd.Timestamp | float | None = None,
) -> None:
    """Draw setting changes and notes (``Data.marks``) as dashed vertical lines over the whole chart (every
    subplot), each with a label written along the line, so long texts are not cut off by the next mark.

    Only marks inside the chart's x range are drawn: from ``start`` to ``end`` (times, or Unix seconds) when
    given. ``x`` maps a time to the chart's x value, for example a day label on a bar chart (``on_days``); a
    time it maps to None is outside the chart. Marks that land on the same x share one line, labelled with how
    many there are. ``show`` shortens a label to fit the chart's height; the full text is in its tooltip."""
    if marks is None or marks.empty:
        return
    tz_ = tz()
    lo = pd.Timestamp(start, unit="s", tz="UTC").tz_convert(tz_) if isinstance(start, (int, float)) else start
    hi = pd.Timestamp(end, unit="s", tz="UTC").tz_convert(tz_) if isinstance(end, (int, float)) else end
    grouped: dict[object, list[tuple[str, str, str]]] = {}
    for time_, text, kind in marks[["time", "text", "kind"]].itertuples(index=False):
        if (lo is not None and time_ < lo) or (hi is not None and time_ > hi):
            continue
        pos = x(time_) if x is not None else time_
        if pos is None:
            continue
        # Plotly reads <b>, <br> and the like in texts; a note is the user's own words, so escape it.
        grouped.setdefault(pos, []).append((kind, f"{time_:%d-%m %H:%M}", html.escape(text)))
    for pos, items in grouped.items():
        kinds = {k for k, _, _ in items}
        color = MARK_COLORS.get(kinds.pop(), "#495057") if len(kinds) == 1 else MARK_COLORS["setting"]
        text = items[0][2] if len(items) == 1 else f"{len(items)} wijzigingen"
        fig.add_shape(
            type="line",
            x0=pos,
            x1=pos,
            xref="x",
            y0=0,
            y1=1,
            yref="paper",
            line=dict(color=color, width=1, dash="dash"),
            layer="above",
        )
        fig.add_annotation(
            x=pos,
            xref="x",
            y=1,
            yref="paper",
            xanchor="right",
            yanchor="top",
            textangle=-90,
            text=text,
            name=MARK_NAME,
            # Wrapped: a tooltip wider than a half-width chart is cut off at its edges.
            hovertext="<br>".join("<br>".join(textwrap.wrap(f"{when} {t}", MARK_HOVER_CHARS)) for _, when, t in items),
            showarrow=False,
            font=dict(size=MARK_FONT_PX, color=color),
            bgcolor="rgba(255,255,255,0.7)",
        )


def fit_marks(fig: go.Figure) -> None:
    """Shorten the vertical labels of ``mark`` to the chart's final height (set by ``layout``)."""
    # The plot height minus the title, the x axis labels and the legend below it: what a label may use.
    chars = int(((fig.layout.height or 450) - 120) / (MARK_FONT_PX * 0.6))
    for note in fig.layout.annotations:
        if note.name == MARK_NAME:
            note.text = mark_label(note.text, chars)


def show(fig: go.Figure) -> None:
    fit_marks(fig)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


DAYS_NL = ["ma", "di", "wo", "do", "vr", "za", "zo"]


def day_labels(index: pd.DatetimeIndex) -> list[str]:
    """Dutch day labels like 'ma 07-12', independent of the system locale."""
    return [f"{DAYS_NL[d.weekday()]} {d:%d-%m}" for d in index]


# Tooltips for table columns that come back on several pages, by column title. A table gives its own text for a
# column that means something else there (``help=``); that wins over these.
COLUMN_HELP = {
    "Id": "De vaste naam van het register in het profiel van HeatZIE.",
    "Naam": "De naam van het register zoals de pomp of het profiel die noemt.",
    "Rol": "Wat het register betekent voor de pagina's, bijvoorbeeld buitentemperatuur. Pagina's vragen om een rol, "
    "niet om een adres.",
    "Functie": "Hoe HeatZIE het leest: input of holding (twee soorten Modbus-registers), of mqtt/http voor een "
    "sensor of meter.",
    "Adres": "Het nummer van het register in de regelaar (Modbus), of apparaat en veld voor een MQTT-sensor.",
    "Type": "Hoe het getal is opgeslagen: s16/u16 is 16 bits met of zonder minteken, s32/u32 is 32 bits.",
    "Profiel": "Zoals het register nu in het profiel staat: functie, adres, type en de deler (factor).",
    "Toelichting": "Waarom HeatZIE tot deze conclusie komt.",
    "Kamer": "De naam van de kamer.",
    "Verdieping": "Op welke verdieping de kamer ligt; de lijst stel je in op Instellingen.",
    "Groep": "Welk deel van het huis, bijvoorbeeld voor- of achterzijde; de lijst stel je in op Instellingen.",
    "Verwarming": "Hoe de kamer verwarmd wordt: vloerverwarming, een radiator of een convector.",
    "Soort": (
        "Wat voor kamer het is. Bepaalt bij welke temperatuur de kamer op Huis koel, goed of warm kleurt: "
        "een slaapkamer mag koeler zijn, een badkamer warmer. Leeg telt als woonruimte."
    ),
    "Wanneer": "Datum en tijd.",
    "Buiten (°C)": "Gemiddelde buitentemperatuur, gemeten door de buitenvoeler van de pomp.",
    "kWh": "Elektriciteit die de warmtepomp gebruikte, gemeten door de kWh-meter of berekend door de pomp.",
}


def column_help(columns, help: dict[str, str] | None = None, config: dict | None = None) -> dict:
    """A ``column_config`` that gives every column a tooltip: the table's own text from ``help``, else the shared one
    from ``COLUMN_HELP``. A column that already has a config keeps it and gets the tooltip if it had none."""
    out = dict(config or {})
    for col in columns:
        text = (help or {}).get(col) or COLUMN_HELP.get(col)
        if not text:
            continue
        cfg = out.get(col)
        if cfg is None:
            out[col] = st.column_config.Column(help=text)
        elif isinstance(cfg, str):
            out[col] = st.column_config.Column(cfg, help=text)
        elif not cfg.get("help"):
            out[col] = {**cfg, "help": text}
    return out


def table(df, help: dict[str, str] | None = None, column_config: dict | None = None, **kw):
    """``st.dataframe`` with an explanation per column, shown when you hover over the column title. ``df`` is a
    DataFrame or a pandas Styler (for coloured cells)."""
    columns = df.columns if isinstance(df, pd.DataFrame) else df.data.columns
    return st.dataframe(df, column_config=column_help(columns, help, column_config), **kw)


def editor(df: pd.DataFrame, help: dict[str, str] | None = None, column_config: dict | None = None, **kw):
    """``st.data_editor`` with an explanation per column, shown when you hover over the column title."""
    return st.data_editor(df, column_config=column_help(df.columns, help, column_config), **kw)

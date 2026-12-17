"""SQLite storage: a narrow samples table (ts, id, value) plus 5-minute aggregates.

Raw samples are kept for ``raw_days``; older ones are folded into the
``samples_5m`` table (avg/min/max per register per bucket) and deleted.
Aggregates are kept for ``agg_days``.

Averages are meaningless for states (priority, SG Ready, ...), so the
collector also writes every change of such a register to ``changes``. That log
is small and exact, and is kept as long as the aggregates. WAL mode lets the collector write while
the UI reads from another process.

Short events (compressor runs, hot water charges) do not survive averaging,
so the collector also stores one row per finished event in ``events``, with a
JSON summary (see ``heatzie.events``). Kept as long as the aggregates.

A summary per finished day (see ``heatzie.daily``) goes to ``daily``, one row
per day and key, and is kept without an end date. ``notes`` is the user's own
logbook ("filter cleaned", "radiator valve opened"), also kept forever.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

BUCKET_S = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts    INTEGER NOT NULL,
    id    TEXT    NOT NULL,
    value REAL
);
CREATE INDEX IF NOT EXISTS samples_id_ts ON samples (id, ts);
CREATE INDEX IF NOT EXISTS samples_ts ON samples (ts);

CREATE TABLE IF NOT EXISTS samples_5m (
    ts    INTEGER NOT NULL,
    id    TEXT    NOT NULL,
    avg   REAL,
    min   REAL,
    max   REAL,
    n     INTEGER NOT NULL,
    PRIMARY KEY (id, ts)
);

CREATE TABLE IF NOT EXISTS registers (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    role       TEXT,
    function   TEXT NOT NULL,
    address    INTEGER NOT NULL,
    type       TEXT NOT NULL,
    unit       TEXT,
    status     TEXT NOT NULL,   -- found | missing | not_found | error
    raw        TEXT,            -- JSON list of raw words
    value      REAL,
    error      TEXT,
    probed_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS changes (
    ts    INTEGER NOT NULL,
    id    TEXT    NOT NULL,
    value REAL,
    PRIMARY KEY (id, ts)
);

CREATE TABLE IF NOT EXISTS events (
    kind  TEXT    NOT NULL,
    start INTEGER NOT NULL,
    end   INTEGER NOT NULL,
    data  TEXT    NOT NULL,   -- JSON summary
    PRIMARY KEY (kind, start)
);

CREATE TABLE IF NOT EXISTS daily (
    day   TEXT NOT NULL,    -- local date, YYYY-MM-DD
    key   TEXT NOT NULL,    -- see heatzie.daily.KEYS
    value REAL,
    PRIMARY KEY (day, key)
);

CREATE TABLE IF NOT EXISTS notes (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    INTEGER NOT NULL,
    text  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


@dataclass(frozen=True)
class ProbeRow:
    id: str
    name: str
    role: str | None
    function: str
    address: int
    type: str
    unit: str
    status: str
    raw: list[int] | None
    value: float | None
    error: str | None
    probed_at: int


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One connection per thread (Streamlit serves sessions from several threads), one transaction per call."""
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.path, timeout=10)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            self._local.con = con
        with con:
            yield con

    # --- writing ------------------------------------------------------------

    def insert_samples(self, ts: int, values: Iterable[tuple[str, float | None]]) -> int:
        rows = [(ts, rid, value) for rid, value in values]
        with self._connect() as con:
            con.executemany("INSERT INTO samples (ts, id, value) VALUES (?, ?, ?)", rows)
        return len(rows)

    def insert_changes(self, ts: int, values: Iterable[tuple[str, float | None]]) -> None:
        with self._connect() as con:
            con.executemany(
                "INSERT OR REPLACE INTO changes (ts, id, value) VALUES (?, ?, ?)",
                [(ts, rid, value) for rid, value in values],
            )

    def save_probe(self, rows: Iterable[ProbeRow]) -> None:
        with self._connect() as con:
            con.execute("DELETE FROM registers")
            con.executemany(
                "INSERT INTO registers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        r.id,
                        r.name,
                        r.role,
                        r.function,
                        r.address,
                        r.type,
                        r.unit,
                        r.status,
                        json.dumps(r.raw) if r.raw is not None else None,
                        r.value,
                        r.error,
                        r.probed_at,
                    )
                    for r in rows
                ],
            )

    def save_events(self, kind: str, rows: Iterable[tuple[int, int, dict[str, float | None]]]) -> int:
        """Store finished events; an event with the same kind and start replaces the earlier row."""
        data = [(kind, start, end, json.dumps(summary)) for start, end, summary in rows]
        with self._connect() as con:
            con.executemany("INSERT OR REPLACE INTO events (kind, start, end, data) VALUES (?, ?, ?, ?)", data)
        return len(data)

    def save_daily(self, days: dict[str, dict[str, float]], overwrite: bool = True) -> int:
        """Store day summaries. Without ``overwrite`` only keys a day does not have yet are added."""
        verb = "INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE"
        rows = [(day, key, value) for day, values in days.items() for key, value in values.items()]
        with self._connect() as con:
            con.executemany(f"{verb} INTO daily (day, key, value) VALUES (?, ?, ?)", rows)
        return len(rows)

    def add_note(self, ts: int, text: str) -> int:
        with self._connect() as con:
            return con.execute("INSERT INTO notes (ts, text) VALUES (?, ?)", (int(ts), text.strip())).lastrowid

    def update_note(self, note_id: int, ts: int, text: str) -> None:
        with self._connect() as con:
            con.execute("UPDATE notes SET ts = ?, text = ? WHERE id = ?", (int(ts), text.strip(), note_id))

    def delete_note(self, note_id: int) -> None:
        with self._connect() as con:
            con.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    def notes(self, since: int = 0, until: int | None = None) -> list[tuple[int, int, str]]:
        """(id, ts, text) of the notes in [since, until), oldest first."""
        with self._connect() as con:
            return con.execute(
                "SELECT id, ts, text FROM notes WHERE ts >= ? AND ts < ? ORDER BY ts, id",
                (since, until if until is not None else 2**62),
            ).fetchall()

    def set_meta(self, **items: object) -> None:
        with self._connect() as con:
            con.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(k, json.dumps(v)) for k, v in items.items()],
            )

    # --- reading ------------------------------------------------------------

    def meta(self) -> dict[str, object]:
        with self._connect() as con:
            return {k: json.loads(v) for k, v in con.execute("SELECT key, value FROM meta")}

    def probe_results(self) -> list[ProbeRow]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT id, name, role, function, address, type, unit, status, raw, value, error, probed_at "
                "FROM registers ORDER BY function, address"
            ).fetchall()
        return [
            ProbeRow(
                id=rid,
                name=name,
                role=role,
                function=function,
                address=address,
                type=type_,
                unit=unit,
                status=status,
                raw=json.loads(raw) if raw else None,
                value=value,
                error=error,
                probed_at=probed_at,
            )
            for rid, name, role, function, address, type_, unit, status, raw, value, error, probed_at in rows
        ]

    def latest(self) -> dict[str, tuple[int, float | None]]:
        """Most recent raw sample per register id.

        Runs on every UI refresh, so it seeks in the (id, ts) index instead of
        scanning it: the CTE walks the distinct ids one index seek at a time,
        then takes the newest row of each."""
        with self._connect() as con:
            rows = con.execute(
                """
                WITH RECURSIVE ids(id) AS (
                    SELECT MIN(id) FROM samples
                    UNION ALL
                    SELECT (SELECT MIN(id) FROM samples WHERE id > ids.id) FROM ids WHERE ids.id IS NOT NULL
                )
                SELECT s.id, s.ts, s.value FROM ids
                JOIN samples s ON s.rowid = (SELECT rowid FROM samples WHERE id = ids.id ORDER BY ts DESC LIMIT 1)
                """
            ).fetchall()
        return {rid: (ts, value) for rid, ts, value in rows}

    def last_changes(self) -> dict[str, float | None]:
        """Most recent logged state per register id."""
        with self._connect() as con:
            rows = con.execute(
                "SELECT c.id, c.value FROM changes c "
                "JOIN (SELECT id, MAX(ts) AS ts FROM changes GROUP BY id) m ON m.id = c.id AND m.ts = c.ts"
            ).fetchall()
        return dict(rows)

    def changes(self, ids: list[str], since: int, until: int | None = None) -> list[tuple[int, str, float | None]]:
        """State changes in the window, plus the last change before it (the state at ``since``)."""
        until = until if until is not None else int(time.time()) + 1
        rows: list[tuple[int, str, float | None]] = []
        with self._connect() as con:
            for rid in ids:
                before = con.execute(
                    "SELECT ts, id, value FROM changes WHERE id = ? AND ts < ? ORDER BY ts DESC LIMIT 1", (rid, since)
                ).fetchone()
                if before:
                    rows.append(before)
                rows += con.execute(
                    "SELECT ts, id, value FROM changes WHERE id = ? AND ts >= ? AND ts < ? ORDER BY ts",
                    (rid, since, until),
                ).fetchall()
        return sorted(rows)

    def events(self, kind: str, since: int, until: int | None = None) -> list[tuple[int, int, dict]]:
        """Stored events of ``kind`` that start in [since, until)."""
        until = until if until is not None else int(time.time()) + 1
        with self._connect() as con:
            rows = con.execute(
                "SELECT start, end, data FROM events WHERE kind = ? AND start >= ? AND start < ? ORDER BY start",
                (kind, since, until),
            ).fetchall()
        return [(start, end, json.loads(data)) for start, end, data in rows]

    def daily(self, since: str, until: str | None = None) -> list[tuple[str, str, float | None]]:
        """Stored day summaries from day ``since`` up to (not including) ``until`` (both 'YYYY-MM-DD')."""
        with self._connect() as con:
            return con.execute(
                "SELECT day, key, value FROM daily WHERE day >= ? AND day < ? ORDER BY day",
                (since, until or "9999-12-31"),
            ).fetchall()

    def oldest(self) -> int | None:
        """Timestamp of the oldest sample, raw or aggregated."""
        with self._connect() as con:
            agg = con.execute("SELECT MIN(ts) FROM samples_5m").fetchone()[0]
            raw = con.execute("SELECT MIN(ts) FROM samples").fetchone()[0]
        return min((t for t in (agg, raw) if t is not None), default=None)

    def oldest_raw(self) -> int | None:
        """Timestamp of the oldest raw sample: before it there are only aggregates."""
        with self._connect() as con:
            return con.execute("SELECT MIN(ts) FROM samples").fetchone()[0]

    def series(
        self, ids: list[str], since: int, until: int | None = None, step: int | None = None
    ) -> list[tuple[int, str, float | None]]:
        """Samples for ``ids`` between ``since`` and ``until``: aggregates where raw data is gone.

        With ``step`` (seconds) the raw samples are averaged per step in the database, so a long period costs
        one row per step instead of every sample; empty samples are left out then."""
        if not ids:
            return []
        raw = (
            f"SELECT (ts / {int(step)}) * {int(step)} AS ts, id, AVG(value) FROM samples "
            f"WHERE id IN ({{marks}}) AND ts >= ? AND ts < ? AND value IS NOT NULL GROUP BY 1, id"
            if step and step > 1
            else "SELECT ts, id, value FROM samples WHERE id IN ({marks}) AND ts >= ? AND ts < ?"
        )
        until = until if until is not None else int(time.time()) + 1
        marks = ",".join("?" * len(ids))
        with self._connect() as con:
            oldest_raw = con.execute(f"SELECT MIN(ts) FROM samples WHERE id IN ({marks})", ids).fetchone()[0]
            agg_until = min(until, oldest_raw) if oldest_raw is not None else until
            rows = con.execute(
                f"SELECT ts, id, avg FROM samples_5m WHERE id IN ({marks}) AND ts >= ? AND ts < ? "
                f"UNION ALL {raw.format(marks=marks)} "
                f"ORDER BY ts",
                [*ids, since, agg_until, *ids, since, until],
            ).fetchall()
        return rows

    # --- housekeeping ---------------------------------------------------------

    def downsample(
        self,
        now: int | None = None,
        raw_days: float = 7,
        agg_days: float = 730,
        event_days: float | None = None,
        keep_changes: tuple[str, ...] = (),
    ) -> tuple[int, int]:
        """Fold raw samples older than ``raw_days`` into 5-minute buckets; prune old aggregates.

        Events go after ``event_days`` (default: as long as the aggregates). The change log of the registers in
        ``keep_changes`` (settings) is kept forever: it is small and the history of a setting stays useful.

        Only whole buckets are folded, so a bucket is never split between tables.
        Returns (raw rows folded, aggregate rows deleted).
        """
        now = int(now if now is not None else time.time())
        cutoff = (now - int(raw_days * 86400)) // BUCKET_S * BUCKET_S
        agg_cutoff = now - int(agg_days * 86400)
        event_cutoff = now - int((agg_days if event_days is None else event_days) * 86400)
        keep = ",".join("?" * len(keep_changes))
        with self._connect() as con:
            con.execute(
                f"""
                INSERT INTO samples_5m (ts, id, avg, min, max, n)
                SELECT (ts / {BUCKET_S}) * {BUCKET_S} AS bucket, id, AVG(value), MIN(value), MAX(value), COUNT(*)
                FROM samples WHERE ts < ? AND value IS NOT NULL GROUP BY bucket, id
                ON CONFLICT(id, ts) DO UPDATE SET
                    avg = (samples_5m.avg * samples_5m.n + excluded.avg * excluded.n) / (samples_5m.n + excluded.n),
                    min = MIN(samples_5m.min, excluded.min),
                    max = MAX(samples_5m.max, excluded.max),
                    n   = samples_5m.n + excluded.n
                """,
                (cutoff,),
            )
            folded = con.execute("DELETE FROM samples WHERE ts < ?", (cutoff,)).rowcount
            pruned = con.execute("DELETE FROM samples_5m WHERE ts < ?", (agg_cutoff,)).rowcount
            con.execute("DELETE FROM events WHERE start < ?", (event_cutoff,))
            # Keep the newest change per register even if it is old: it is still the current state.
            con.execute(
                "DELETE FROM changes WHERE ts < ? AND ts < (SELECT MAX(ts) FROM changes c WHERE c.id = changes.id)"
                + (f" AND id NOT IN ({keep})" if keep_changes else ""),
                (agg_cutoff, *keep_changes),
            )
        return folded, pruned

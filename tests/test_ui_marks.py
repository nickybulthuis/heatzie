"""Setting changes and notes drawn as vertical lines in the time charts (``heatzie.ui.common.mark``)."""

import pandas as pd
import plotly.graph_objects as go

from heatzie.ui import common as c

TZ = "Europe/Amsterdam"


def t(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz=TZ)


def marks(*rows: tuple[str, str, str]) -> pd.DataFrame:
    return pd.DataFrame([(t(when), text, kind) for when, text, kind in rows], columns=["time", "text", "kind"])


def test_labels_are_vertical_with_the_full_text_in_the_tooltip():
    fig = go.Figure(layout=dict(height=300))
    long = "Stooklijn verschuiving -2 → -1 en nog veel meer tekst die niet past"
    c.mark(fig, marks(("2026-12-10 12:00", long, "setting")))
    c.fit_marks(fig)
    (note,) = fig.layout.annotations
    assert note.textangle == -90
    assert note.text.endswith("…") and len(note.text) < len(long)
    assert note.hovertext.replace("<br>", " ").endswith(long)
    assert len(fig.layout.shapes) == 1


def test_short_labels_stay_whole():
    fig = go.Figure(layout=dict(height=400))
    c.mark(fig, marks(("2026-12-10 12:00", "Stooklijn 6 → 7", "setting")))
    c.fit_marks(fig)
    assert fig.layout.annotations[0].text == "Stooklijn 6 → 7"


def test_only_marks_inside_the_range_are_drawn():
    fig = go.Figure()
    c.mark(
        fig,
        marks(("2026-12-01 12:00", "te vroeg", "note"), ("2026-12-10 12:00", "erin", "note")),
        start=t("2026-12-05"),
        end=t("2026-12-18"),
    )
    assert [a.text for a in fig.layout.annotations] == ["erin"]


def test_marks_on_the_same_bar_share_one_line():
    index = pd.date_range("2026-12-08", periods=3, freq="D", tz=TZ)
    fig = go.Figure(go.Bar(x=c.day_labels(index), y=[1, 2, 3]))
    c.mark(
        fig,
        marks(
            ("2026-12-09 08:00", "Stooklijn 6 → 7", "setting"),
            ("2026-12-09 20:00", "filter schoongemaakt", "note"),
            ("2026-12-20 08:00", "na de grafiek", "note"),
        ),
        c.on_days(index),
    )
    (note,) = fig.layout.annotations
    assert note.x == c.day_labels(index)[1]
    assert note.text == "2 wijzigingen"
    assert "Stooklijn 6 → 7" in note.hovertext and "filter schoongemaakt" in note.hovertext


def test_note_text_is_escaped():
    fig = go.Figure()
    c.mark(fig, marks(("2026-12-10 12:00", "<b>vet</b>", "note")))
    assert "<b>" not in fig.layout.annotations[0].text


def test_in_bins_maps_a_time_to_its_period():
    starts = pd.DatetimeIndex([t("2026-11-01"), t("2026-12-01")])
    find = c.in_bins(starts, ["nov", "dec"], pd.DateOffset(months=1))
    assert find(t("2026-10-31 23:00")) is None
    assert find(t("2026-11-30 23:59")) == "nov"
    assert find(t("2026-12-31 12:00")) == "dec"
    assert find(t("2027-01-01 00:00")) is None


def test_nothing_to_mark():
    fig = go.Figure()
    c.mark(fig, None)
    c.mark(fig, marks())
    assert not fig.layout.annotations and not fig.layout.shapes

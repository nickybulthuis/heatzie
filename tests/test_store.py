import pytest

from heatzie.db.store import BUCKET_S, ProbeRow, Store

DAY = 86400
NOW = 1_765_000_200  # multiple of BUCKET_S


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.sqlite")


def test_insert_and_latest(store):
    store.insert_samples(100, [("a", 1.0), ("b", 2.0)])
    store.insert_samples(130, [("a", 1.5), ("b", None)])
    assert store.latest() == {"a": (130, 1.5), "b": (130, None)}


def test_latest_per_id_even_when_an_id_stopped_answering(store):
    for ts in range(0, 600, 30):
        store.insert_samples(ts, [("a", ts / 10), ("c", -ts)])
    store.insert_samples(10, [("b", 7.0)])  # polled once, long ago
    store.insert_samples(5, [("a", 99.0)])  # out of order: not the latest
    assert store.latest() == {"a": (570, 57.0), "b": (10, 7.0), "c": (570, -570.0)}
    assert Store(store.path).latest() == store.latest()


def test_latest_on_empty_store(store):
    assert store.latest() == {}


def test_meta_roundtrip(store):
    store.set_meta(status="ok", n=3)
    store.set_meta(status="error")
    assert store.meta() == {"status": "error", "n": 3}


def test_probe_rows_replace_previous(store):
    row = ProbeRow("a", "A", "outdoor_temp", "input", 1, "s16", "°C", "found", [47], 4.7, None, 1)
    store.save_probe([row])
    store.save_probe([row])
    assert store.probe_results() == [row]


def test_downsample_folds_old_raw_into_buckets(store):
    old = NOW - 8 * DAY
    store.insert_samples(old, [("a", 1.0)])
    store.insert_samples(old + 30, [("a", 3.0)])
    store.insert_samples(old + 60, [("a", None)])
    store.insert_samples(NOW - 60, [("a", 10.0)])
    folded, pruned = store.downsample(NOW, raw_days=7, agg_days=730)
    assert folded == 3 and pruned == 0
    rows = store.series(["a"], since=0, until=NOW + 1)
    assert rows[0] == (old // BUCKET_S * BUCKET_S, "a", 2.0)
    assert rows[-1] == (NOW - 60, "a", 10.0)
    assert len(rows) == 2


def test_downsample_twice_merges_into_same_bucket(store):
    bucket = (NOW - 8 * DAY) // BUCKET_S * BUCKET_S
    store.insert_samples(bucket, [("a", 1.0)])
    store.downsample(NOW)
    store.insert_samples(bucket + 10, [("a", 3.0)])  # late arrival in an already folded bucket
    store.downsample(NOW)
    assert store.series(["a"], 0, NOW) == [(bucket, "a", 2.0)]


def test_retention_prunes_old_aggregates(store):
    store.insert_samples(NOW - 800 * DAY, [("a", 1.0)])
    store.downsample(NOW, raw_days=7, agg_days=730)
    assert store.series(["a"], 0, NOW) == []


def test_changes_include_state_before_window(store):
    store.insert_changes(100, [("prio", 10.0)])
    store.insert_changes(200, [("prio", 20.0)])
    store.insert_changes(300, [("prio", 30.0)])
    assert store.changes(["prio"], since=250, until=1000) == [(200, "prio", 20.0), (300, "prio", 30.0)]
    assert store.last_changes() == {"prio": 30.0}


def test_retention_keeps_newest_change(store):
    store.insert_changes(NOW - 900 * DAY, [("mode", 1.0)])
    store.insert_changes(NOW - 800 * DAY, [("prio", 10.0)])
    store.insert_changes(NOW - 799 * DAY, [("prio", 20.0)])
    store.downsample(NOW, agg_days=730)
    # Old changes go, but the newest per register stays: it is still the current state.
    assert store.last_changes() == {"mode": 1.0, "prio": 20.0}
    assert store.changes(["prio"], 0, NOW) == [(NOW - 799 * DAY, "prio", 20.0)]


def test_series_with_a_step_averages_in_the_database(tmp_path):
    """A period with very many samples (say ten per second) must come back as one row per step and register."""
    store = Store(tmp_path / "db.sqlite")
    for ts in range(1000, 1120):
        store.insert_samples(ts, [("a", float(ts % 60 < 30)), ("a", None), ("b", 20.0)])
    rows = store.series(["a", "b"], 1000, 1120, step=60)
    assert sorted(rows) == [
        (960, "a", 0.0),
        (960, "b", 20.0),
        (1020, "a", 0.5),
        (1020, "b", 20.0),
        (1080, "a", 0.75),  # 30 of the 40 seconds in this last bucket
        (1080, "b", 20.0),
    ]
    assert len(store.series(["a", "b"], 1000, 1120)) == 360  # without a step: every sample


def test_notes_are_kept_edited_and_deleted(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    first = store.add_note(1000, "  filter schoongemaakt ")
    store.add_note(2000, "radiatorkraan open")
    assert store.notes() == [(first, 1000, "filter schoongemaakt"), (first + 1, 2000, "radiatorkraan open")]
    assert [n[2] for n in store.notes(1500)] == ["radiatorkraan open"]
    store.update_note(first, 3000, " filter vervangen ")
    assert store.notes()[-1] == (first, 3000, "filter vervangen")
    store.delete_note(first)
    assert len(store.notes()) == 1


def test_downsample_keeps_setting_changes_and_prunes_events_on_their_own_schedule(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    day = 86400
    now = 1000 * day
    store.insert_changes(now - 900 * day, [("heating_curve_s1", 6.0), ("priority", 10.0)])
    store.insert_changes(now - 800 * day, [("heating_curve_s1", 7.0), ("priority", 20.0)])
    store.save_events("compressor_run", [(now - 100 * day, now - 100 * day + 600, {"minutes": 10.0})])
    store.downsample(now, raw_days=7, agg_days=730, event_days=30, keep_changes=("heating_curve_s1",))
    assert [v for _, _, v in store.changes(["heating_curve_s1"], 0, now)] == [6.0, 7.0]
    assert [v for _, _, v in store.changes(["priority"], 0, now)] == [20.0]  # only the current state is left
    assert store.events("compressor_run", 0, now) == []

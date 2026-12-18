import pandas as pd
import pytest

from heatzie import events as ev
from heatzie.db.store import Store

TZ = "Europe/Amsterdam"


def minutes(n: int, start: str = "2025-01-01 10:00") -> pd.DatetimeIndex:
    return pd.date_range(pd.Timestamp(start, tz=TZ), periods=n, freq="1min")


def test_compressor_runs_with_hot_water_share_and_energy():
    idx = minutes(30)
    hz = [0] * 5 + [40] * 10 + [0] * 5 + [70] * 5 + [0] * 5
    df = pd.DataFrame(
        {"compressor_hz": hz, "electric_power": [600 if h else 0 for h in hz], "outdoor_temp": 2.0}, index=idx
    )
    prio = pd.Series([10, 20, 10], index=[idx[0], idx[20], idx[25]], dtype=float)
    runs = ev.detect(ev.COMPRESSOR_RUN, df, {"priority": prio}, idx[0], idx[-1], 300)
    assert len(runs) == 2
    assert runs["minutes"].tolist() == [10, 5]
    assert runs["max_hz"].tolist() == [40, 70]
    assert runs["dhw"].tolist() == [0, 1]
    assert runs["kwh"].tolist() == pytest.approx([0.1, 0.05])


def test_dhw_charges_temperature_before_and_after_and_elk():
    idx = minutes(30)
    # The charge sensor (BT6) drives the charge; the top (BT7) sits in the hot layer and barely moves.
    charge = [45.0] * 10 + [45.0 + i for i in range(10)] + [55.0] * 10
    top = [50.0] * 10 + [50.0 + i / 10 for i in range(10)] + [51.0] * 10
    df = pd.DataFrame({"dhw_charge": charge, "dhw_top": top, "compressor_hz": 60.0}, index=idx)
    prio = pd.Series([10, 20, 10], index=[idx[0], idx[10], idx[20]], dtype=float)
    aux = pd.Series([0, 1, 0], index=[idx[0], idx[17], idx[19]], dtype=float)
    charges = ev.detect(ev.DHW_CHARGE, df, {"priority": prio, "aux_heater": aux}, idx[0], idx[-1], 300)
    assert len(charges) == 1
    row = charges.iloc[0]
    assert (row["minutes"], row["charge_start"], row["charge_end"], row["aux_minutes"]) == (10, 45, 54, 2)
    assert (row["top_start"], row["top_end"]) == pytest.approx((50, 50.9))
    assert pd.isna(row["kwh"])  # no power readings: unknown, not 0
    assert ev.detect(ev.DHW_CHARGE, df, {}, idx[0], idx[-1], 300).empty


def test_finished_drops_events_cut_off_by_the_data():
    idx = minutes(60)
    events = pd.DataFrame({"start": [idx[0], idx[20], idx[55]], "end": [idx[5], idx[30], idx[59]]})
    kept = ev.finished(events, idx[0], idx[-1], 120)
    assert kept["start"].tolist() == [idx[20]]


def test_store_roundtrip_and_retention(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    idx = minutes(20)
    df = pd.DataFrame({"compressor_hz": [0] * 5 + [50] * 10 + [0] * 5}, index=idx)
    runs = ev.detect(ev.COMPRESSOR_RUN, df, {}, idx[0], idx[-1], 300)
    assert store.save_events(ev.COMPRESSOR_RUN, ev.to_rows(runs)) == 1
    assert store.save_events(ev.COMPRESSOR_RUN, ev.to_rows(runs)) == 1  # same start: replaced
    back = ev.from_rows(ev.COMPRESSOR_RUN, store.events(ev.COMPRESSOR_RUN, 0), TZ)
    assert len(back) == 1
    assert back["start"].iloc[0] == runs["start"].iloc[0]
    assert back["max_hz"].iloc[0] == 50
    assert pd.isna(back["dhw"].iloc[0])
    end = int(idx[-1].timestamp())
    store.downsample(end + 800 * 86400, raw_days=7, agg_days=730)
    assert store.events(ev.COMPRESSOR_RUN, 0) == []


def _gap_run(starts_after, off_in_gap=False):
    """The compressor runs 10 minutes, the data stops for 20 minutes, then it runs 10 more."""
    idx = minutes(10).append(minutes(10, "2025-01-01 10:30"))
    hz = [40.0] * 20
    df = pd.DataFrame({"compressor_hz": hz, "outdoor_temp": 2.0}, index=idx)
    if starts_after is not None:
        df["compressor_starts"] = [5.0] * 10 + [float(starts_after)] * 10
    if off_in_gap:
        df.loc[pd.Timestamp("2025-01-01 10:20", tz=TZ)] = {
            "compressor_hz": 0.0,
            "outdoor_temp": 2.0,
            "compressor_starts": 5.0,
        }
        df = df.sort_index()
    return ev.compressor_runs(df, None, 300)


def test_run_continues_across_a_data_gap_without_a_new_start():
    runs = _gap_run(starts_after=5)
    assert len(runs) == 1
    assert runs["minutes"].iloc[0] == 40  # 10:00 up to one step after the last sample at 10:39


def test_data_gap_with_a_new_start_ends_the_run():
    assert len(_gap_run(starts_after=6)) == 2


def test_data_gap_without_a_start_counter_ends_the_run():
    assert len(_gap_run(starts_after=None)) == 2


def test_compressor_seen_off_in_the_gap_ends_the_run():
    # A sample shows it off: two runs, even though the counter did not move (it may lag behind).
    assert len(_gap_run(starts_after=5, off_in_gap=True)) == 2

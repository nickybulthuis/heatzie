from pathlib import Path

import pandas as pd
import pytest

from heatzie import daily
from heatzie.collector.service import backfill_simulation
from heatzie.config import Settings
from heatzie.db.store import Store

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"

TZ = "Europe/Amsterdam"


def ts(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz=TZ)


def test_coverage_counts_measured_hours_per_day():
    idx = pd.date_range(ts("2026-12-01 00:00"), ts("2026-12-01 23:59"), freq="60s")
    idx = idx[(idx.hour < 6) | (idx.hour >= 12)]  # six hours missing
    cov = daily.coverage(idx, max_gap_s=600)
    assert cov.iloc[0] == pytest.approx(18 / 24, abs=0.01)


def test_coverage_knows_the_25_hour_day():
    idx = pd.date_range(ts("2026-10-25 00:00"), ts("2026-10-25 23:59"), freq="60s")
    assert daily.coverage(idx, 600).iloc[0] == pytest.approx(1.0, abs=0.01)


def test_summarize_counts_running_time_charges_and_means():
    idx = pd.date_range(ts("2026-12-01 00:00"), ts("2026-12-02 23:59"), freq="60s")
    hz = pd.Series(0.0, index=idx)
    hz[(idx.hour >= 2) & (idx.hour < 4)] = 50.0  # two hours a day
    df = pd.DataFrame({"compressor_hz": hz, "outdoor_temp": 5.0, "electric_power": 1000.0})
    prio = pd.Series(
        [0.0, 20.0, 0.0],
        index=[ts("2026-11-30 12:00"), ts("2026-12-01 03:00"), ts("2026-12-01 04:00")],
    )
    out = daily.summarize(df, {"priority": prio}, ts("2026-12-01"), ts("2026-12-03"), 600)
    assert list(out.index) == [ts("2026-12-01"), ts("2026-12-02")]
    assert out["compressor_h"].tolist() == pytest.approx([2.0, 2.0], abs=0.02)
    assert out["compressor_dhw_h"].tolist() == pytest.approx([1.0, 0.0], abs=0.02)
    assert out["dhw_charges"].tolist() == [1.0, 0.0]
    assert out["kwh"].tolist() == pytest.approx([24.0, 24.0], abs=0.1)
    assert out["outdoor_mean"].tolist() == [5.0, 5.0]
    assert out["aux_h"].isna().all()  # no aux register: unknown, not zero


def test_rows_round_trip():
    out = pd.DataFrame({"kwh": [3.0], "coverage": [1.0]}, index=pd.DatetimeIndex([ts("2026-12-01")]))
    rows = daily.to_rows(out.reindex(columns=list(daily.KEYS)))
    assert rows == {"2026-12-01": {"kwh": 3.0, "coverage": 1.0}}
    flat = [(d, k, v) for d, kv in rows.items() for k, v in kv.items()]
    back = daily.from_rows(flat, TZ)
    assert back.loc[ts("2026-12-01"), "kwh"] == 3.0


def test_collector_stores_finished_days_and_keeps_exact_values(tmp_path):
    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    end = ts("2026-12-05 12:00").timestamp()
    backfill_simulation(settings, days=3, step_s=120, end=end)
    store = Store(settings.db_path)
    stored = daily.from_rows(store.daily("2026-01-01"), TZ)
    # Days 2, 3 and 4 December; the 5th is today and not finished.
    assert [f"{d:%d}" for d in stored.index] == ["02", "03", "04"]
    assert stored.loc[ts("2026-12-03"), "coverage"] == pytest.approx(1.0, abs=0.02)
    assert stored.loc[ts("2026-12-02"), "coverage"] < 0.6  # history starts at noon
    assert (stored["compressor_h"] > 0).all() and (stored["dhw_charges"] >= 1).all()
    assert store.meta()["daily_until"] == "2026-12-05"

    # Days whose raw samples are gone keep their values; only missing keys are added.
    store.save_daily({"2026-12-03": {"kwh": 999.0}}, overwrite=True)
    with store._connect() as con:
        con.execute("DELETE FROM samples")
    store.set_meta(daily_version=0)
    from heatzie.collector.service import Collector, load_profile

    collector = Collector(settings, load_profile(settings), store, None)
    collector.active = list(collector.profile.registers)
    collector.record_daily(end)
    again = daily.from_rows(store.daily("2026-01-01"), TZ)
    assert again.loc[ts("2026-12-03"), "kwh"] == 999.0


def test_summarize_counts_short_runs_step_hours_and_heating_supply():
    idx = pd.date_range(ts("2026-12-01 00:00"), ts("2026-12-01 23:59"), freq="60s")
    hz = pd.Series(0.0, index=idx)
    hz[(idx.hour == 2) & (idx.minute < 5)] = 30.0  # a five-minute run
    hz[(idx.hour >= 4) & (idx.hour < 6)] = 50.0  # a two-hour run, hot water from 5:00
    supply = pd.Series(30.0, index=idx).where(idx.hour != 5, 55.0)
    df = pd.DataFrame({"compressor_hz": hz, "supply_temp": supply})
    prio = pd.Series([0.0, 20.0, 0.0], index=[ts("2026-11-30 12:00"), ts("2026-12-01 05:00"), ts("2026-12-01 06:00")])
    aux = pd.Series([0.0, 2.0, 0.0], index=[ts("2026-11-30 12:00"), ts("2026-12-01 04:00"), ts("2026-12-01 04:30")])
    out = daily.summarize(df, {"priority": prio, "aux_heater": aux}, ts("2026-12-01"), ts("2026-12-02"), 600)
    row = out.iloc[0]
    assert row["runs"] == 2 and row["short_runs"] == 1
    assert row["aux_h"] == pytest.approx(0.5) and row["aux_step_h"] == pytest.approx(1.0)
    assert row["supply_heating_mean"] == pytest.approx(30.0)  # the hot water hour does not count


def test_summarize_without_data_has_a_date_index():
    days = daily.summarize(pd.DataFrame(), {}, ts("2026-12-01"), ts("2026-12-15"), 60)
    assert days.empty and isinstance(days.index, pd.DatetimeIndex)
    assert not (days.index >= pd.Timestamp(0, unit="s", tz="UTC")).any()  # comparable, as record_daily does


def test_collector_survives_weeks_without_samples(tmp_path):
    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    end = ts("2026-12-05 12:00").timestamp()
    backfill_simulation(settings, days=3, step_s=120, end=end)
    from heatzie.collector.service import Collector, load_profile

    store = Store(settings.db_path)
    collector = Collector(settings, load_profile(settings), store, None)
    collector.active = list(collector.profile.registers)
    # Six weeks on without a sample: whole two-week windows have no data at all.
    later = ts("2027-01-16 12:00").timestamp()
    collector.record_daily(later)
    assert store.meta()["daily_until"] == "2027-01-16"


def test_hourly_log_adds_up_the_hours_of_each_day():
    from heatzie import analysis as a

    # Samples every 5 minutes on 2 December; each shows the energy of the hour before it (1.5 kWh).
    idx = pd.date_range(ts("2026-12-02 00:00"), ts("2026-12-02 23:55"), freq="300s")
    per_day = a.hourly_log_per_day(pd.Series(1.5, index=idx))
    # The samples between 00:00 and 01:00 belong to 23:00-24:00 on the day before.
    assert per_day[ts("2026-12-01")] == pytest.approx(1.5)
    assert per_day[ts("2026-12-02")] == pytest.approx(23 * 1.5)


def test_hourly_log_counts_the_extra_hour_when_the_clocks_go_back():
    from heatzie import analysis as a

    idx = pd.date_range(ts("2026-10-25 01:00"), ts("2026-10-26 00:55"), freq="300s")
    per_day = a.hourly_log_per_day(pd.Series(1.0, index=idx))
    assert per_day[ts("2026-10-25")] == pytest.approx(25.0)


def test_summarize_adds_the_energy_log():
    idx = pd.date_range(ts("2026-12-01 00:00"), ts("2026-12-02 00:55"), freq="300s")
    df = pd.DataFrame(
        {
            "heat_produced_heating": 2.0,
            "heat_produced_dhw": 1.0,
            "energy_used_heating": 0.5,
            "energy_used_dhw": 0.4,
            "aux_energy_heating": 0.0,
            "outdoor_temp": 3.0,
        },
        index=idx,
    )
    out = daily.summarize(df, {}, ts("2026-12-01"), ts("2026-12-02"), 600)
    day = out.loc[ts("2026-12-01")]
    assert day["log_heat_kwh"] == pytest.approx(24 * 3.0)
    assert day["log_heat_kwh_dhw"] == pytest.approx(24 * 1.0)
    assert day["log_kwh"] == pytest.approx(24 * 0.9)
    assert day["log_kwh_dhw"] == pytest.approx(24 * 0.4)
    assert day["log_aux_kwh"] == pytest.approx(0.0)

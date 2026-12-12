import numpy as np
import pandas as pd
import pytest

from heatzie import analysis as a

TZ = "Europe/Amsterdam"


def ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz=TZ)


def series(points: dict[str, float]) -> pd.Series:
    return pd.Series(list(points.values()), index=pd.DatetimeIndex([ts(k) for k in points]))


def test_step_durations_caps_gaps():
    idx = pd.DatetimeIndex([ts("2026-01-01 10:00:00"), ts("2026-01-01 10:00:30"), ts("2026-01-01 12:00:00")])
    d = a.step_durations(idx, max_gap_s=90)
    assert list(d) == [30, 90, 90]  # 1.5 h gap capped; last sample gets min(typical, cap)


def test_kwh_per_day_constant_power():
    idx = pd.date_range(ts("2026-01-01 00:00"), periods=24 * 60, freq="60s")
    power = pd.Series(1000.0, index=idx)  # 1 kW for a day
    kwh = a.kwh_per_day(power, max_gap_s=120)
    assert kwh.iloc[0] == pytest.approx(24.0)


def test_counter_per_day():
    c = series({"2026-01-01 08:00": 100, "2026-01-01 20:00": 104, "2026-01-02 09:00": 106, "2026-01-02 22:00": 110})
    per_day = a.counter_per_day(c)
    assert list(per_day) == [4, 6]


def test_intervals_and_hours_per_state_across_midnight():
    changes = series({"2026-01-01 22:00": 10, "2026-01-02 02:00": 30})
    iv = a.intervals_from_changes(changes, ts("2026-01-01 00:00"), ts("2026-01-02 06:00"))
    assert len(iv) == 2
    hours = a.hours_per_state_per_day(iv)
    assert hours.loc[ts("2026-01-01"), 10] == pytest.approx(2)
    assert hours.loc[ts("2026-01-02"), 10] == pytest.approx(2)
    assert hours.loc[ts("2026-01-02"), 30] == pytest.approx(4)


def test_intervals_clip_to_window_start():
    changes = series({"2025-12-31 12:00": 20, "2026-01-01 03:00": 10})
    iv = a.intervals_from_changes(changes, ts("2026-01-01 00:00"), ts("2026-01-01 04:00"))
    assert iv.iloc[0]["start"] == ts("2026-01-01 00:00")
    assert (iv["end"] - iv["start"]).sum() == pd.Timedelta(hours=4)


def test_entries_per_day_counts_hot_water_charges():
    changes = series({"2026-01-01 06:00": 20, "2026-01-01 06:40": 30, "2026-01-01 19:00": 20, "2026-01-01 19:30": 10})
    iv = a.intervals_from_changes(changes, ts("2026-01-01 00:00"), ts("2026-01-02 00:00"))
    assert a.entries_per_day(iv, 20).iloc[0] == 2


def test_where_intersect_hours():
    prio = a.intervals_from_changes(
        series({"2026-01-01 10:00": 20, "2026-01-01 11:00": 30}), ts("2026-01-01 00:00"), ts("2026-01-01 12:00")
    )
    aux = a.intervals_from_changes(
        series({"2026-01-01 10:30": 1, "2026-01-01 10:45": 2, "2026-01-01 11:30": 0}),
        ts("2026-01-01 00:00"),
        ts("2026-01-01 12:00"),
    )
    hw = a.where(prio, lambda v: v == 20)
    aux_on = a.where(aux, lambda v: v > 0)
    assert len(aux_on) == 1  # 1 and 2 steps merged
    both = a.intersect(hw, aux_on)
    assert a.hours_per_day(both).iloc[0] == pytest.approx(0.5)


def test_time_below():
    s = series({"2026-01-01 10:00": -100, "2026-01-01 10:30": -50, "2026-01-01 11:00": -200, "2026-01-01 11:30": 0})
    assert a.time_below(s, -60, max_gap_s=3600) == pytest.approx(1.0)


def test_thin_limits_points():
    idx = pd.date_range(ts("2026-01-01"), periods=10_000, freq="30s")
    df = pd.DataFrame({"x": range(10_000)}, index=idx)
    assert len(a.thin(df, 500)) <= 520
    assert len(a.thin(df.iloc[:100], 500)) == 100


def test_empty_inputs():
    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([], tz=TZ))
    assert a.kwh_per_day(empty, 60).empty
    assert a.counter_per_day(empty).empty
    assert a.intervals_from_changes(empty, ts("2026-01-01"), ts("2026-01-02")).empty
    assert a.hours_per_state_per_day(a.intervals_from_changes(empty, ts("2026-01-01"), ts("2026-01-02"))).empty


def test_in_spans():
    idx = pd.DatetimeIndex(
        [ts("2026-01-01 09:00"), ts("2026-01-01 10:30"), ts("2026-01-01 11:00"), ts("2026-01-01 12:30")]
    )
    spans = pd.DataFrame(
        {
            "start": [ts("2026-01-01 10:00"), ts("2026-01-01 12:00")],
            "end": [ts("2026-01-01 11:00"), ts("2026-01-01 13:00")],
        }
    )
    assert list(a.in_spans(idx, spans)) == [False, True, False, True]
    assert not a.in_spans(idx, spans.iloc[:0]).any()


def test_curve_by_outdoor():
    df = pd.DataFrame(
        {
            "outdoor": [-0.2, 0.1, 0.3, 4.9, 5.0, 5.2, 10.0],
            "target": [38.0, 38.2, 38.4, 33.0, 33.2, 33.4, 29.0],
            "supply": [37.0, 39.0, 38.0, 33.0, 34.0, 32.0, 29.0],
        }
    )
    curve = a.curve_by_outdoor(df, "outdoor", ["target", "supply", "missing"], min_samples=2)
    assert list(curve.index) == [0.0, 5.0]  # the single 10 °C sample is dropped
    assert curve.loc[0.0, "target"] == pytest.approx(38.2)
    assert curve.loc[5.0, "supply"] == pytest.approx(33.0)
    assert list(curve["n"]) == [3, 3]
    assert "missing" not in curve


def test_span_minutes():
    spans = pd.DataFrame({"start": [ts("2026-01-01 10:00")], "end": [ts("2026-01-01 10:05")]})
    assert list(a.span_minutes(spans)) == [5.0]
    assert a.span_minutes(spans.iloc[:0]).empty


def test_estimate_defrosts():
    idx = pd.date_range(ts("2026-01-01 10:00"), periods=12, freq="30s")
    supply = [35, 35, 30, 28, 27, 33, 35, 35, 30, 35, 35, 35]
    ret = [31, 31, 31, 31, 31, 31, 31, 31, 31, 31, 31, 31]
    hz = [50] * 12
    df = pd.DataFrame({"supply_temp": supply, "return_temp": ret, "compressor_hz": hz}, index=idx)
    spans = a.estimate_defrosts(df, max_gap_s=90)
    # Samples 2-4 form one defrost; the single sample 8 is too short to count.
    assert len(spans) == 1
    assert spans.iloc[0]["start"] == idx[2]
    assert spans.iloc[0]["end"] == idx[4] + pd.Timedelta(seconds=30)


def test_estimate_defrosts_needs_running_compressor_and_columns():
    idx = pd.date_range(ts("2026-01-01 10:00"), periods=4, freq="30s")
    df = pd.DataFrame({"supply_temp": [20] * 4, "return_temp": [25] * 4, "compressor_hz": [0] * 4}, index=idx)
    assert a.estimate_defrosts(df, 90).empty
    assert a.estimate_defrosts(df.drop(columns="compressor_hz"), 90).empty


def test_aux_around_defrosts():
    from heatzie.analysis import aux_around_defrosts

    t = pd.Timestamp("2026-01-10 06:00", tz="Europe/Amsterdam")
    m = pd.Timedelta(minutes=1)
    defrosts = pd.DataFrame({"start": [t, t + 60 * m, t + 70 * m], "end": [t + 5 * m, t + 65 * m, t + 75 * m]})
    # ELK: from 3 min into the first defrost until 10 min after it; and 2 minutes after the second.
    aux = pd.DataFrame({"start": [t + 3 * m, t + 66 * m], "end": [t + 15 * m, t + 68 * m]})
    r = aux_around_defrosts(defrosts, aux, after_min=15)
    assert list(r["minutes"]) == [5, 5, 5]
    assert list(r["aux_during"]) == [2, 0, 0]
    assert list(r["aux_after"]) == [10, 2, 0]  # the second's recovery stops at the third defrost
    assert aux_around_defrosts(defrosts, aux.iloc[0:0])["aux_during"].sum() == 0
    assert aux_around_defrosts(defrosts.iloc[0:0], aux).empty


@pytest.mark.parametrize(
    ("day", "next_day", "hours_in_day"),
    [
        ("2026-03-29", "2026-03-30", 23),  # clocks go forward: a 23-hour day
        ("2026-10-25", "2026-10-26", 25),  # clocks go back: a 25-hour day
        ("2026-12-01", "2026-12-02", 24),
    ],
)
def test_split_at_midnight_uses_calendar_days_around_dst(day, next_day, hours_in_day):
    spans = pd.DataFrame({"start": [ts(f"{day} 00:00")], "end": [ts(f"{next_day} 12:00")]})
    pieces = a.split_at_midnight(spans.assign(value=1.0))
    assert list(pieces["end"].iloc[:1]) == [ts(f"{next_day} 00:00")]
    hours = a.hours_per_day(spans)
    assert hours.loc[ts(day)] == pytest.approx(hours_in_day)
    assert hours.loc[ts(next_day)] == pytest.approx(12)


def test_runs_split_at_gaps_and_end_one_step_after_last_sample():
    flag = series(
        {
            "2025-01-01 10:00": 0,
            "2025-01-01 10:01": 1,
            "2025-01-01 10:02": 1,
            "2025-01-01 10:03": 0,
            "2025-01-01 10:04": 1,
            "2025-01-01 11:00": 1,  # after a gap: a new run
            "2025-01-01 11:01": 0,
        }
    ).astype(bool)
    spans = a.runs(flag, max_gap_s=300)
    assert list(spans["start"]) == [ts("2025-01-01 10:01"), ts("2025-01-01 10:04"), ts("2025-01-01 11:00")]
    # Before a gap the last sample stands for max_gap_s, as in step_durations.
    assert list(spans["end"]) == [ts("2025-01-01 10:03"), ts("2025-01-01 10:09"), ts("2025-01-01 11:01")]
    assert a.runs(flag, max_gap_s=300, min_samples=2)["start"].tolist() == [ts("2025-01-01 10:01")]
    assert a.runs(flag & False, max_gap_s=300).empty


def test_per_span_and_span_index():
    s = series({"2025-01-01 10:00": 1, "2025-01-01 10:01": 5, "2025-01-01 10:02": 3, "2025-01-01 10:05": 7})
    spans = pd.DataFrame(
        {
            "start": [ts("2025-01-01 10:01"), ts("2025-01-01 10:04")],
            "end": [ts("2025-01-01 10:03"), ts("2025-01-01 10:06")],
        }
    )
    assert a.span_index(s.index, spans).tolist() == [-1, 0, 0, 1]
    out = a.per_span(pd.DataFrame({"x": s}), spans, {"top": ("x", "max"), "first": ("x", "first"), "y": ("y", "max")})
    assert out["top"].tolist() == [5, 7]
    assert out["first"].tolist() == [5, 7]
    assert out["y"].isna().all()


def test_energy_kwh():
    s = series({"2025-01-01 10:00": 1000, "2025-01-01 10:30": 1000, "2025-01-01 11:00": 1000})
    assert a.energy_kwh(s, max_gap_s=3600).sum() == pytest.approx(1.5)


def test_boiler_cooling_tells_standing_loss_from_tapping():
    idx = pd.date_range(ts("2025-01-01 00:00"), ts("2025-01-01 12:00"), freq="1min", inclusive="left")
    top = pd.Series(50.0 - 0.4 * (idx - idx[0]).total_seconds() / 3600, index=idx)  # 0.4 K/h standing loss
    top[idx >= ts("2025-01-01 07:00")] -= 8.0  # a shower
    top[(idx >= ts("2025-01-01 09:00")) & (idx < ts("2025-01-01 10:00"))] += 5.0  # a charge
    top[idx >= ts("2025-01-01 10:00")] += 5.0
    charging = pd.DataFrame({"start": [ts("2025-01-01 09:00")], "end": [ts("2025-01-01 10:00")]})
    cooling = a.boiler_cooling(top, charging)
    taps = cooling[cooling["kind"] == a.TAPPING]
    assert len(taps) == 1 and taps["drop"].iloc[0] == pytest.approx(8.0, abs=0.1)
    # The charge and the half hour after it are left out (the bucket of the step into it may stay).
    assert not ((cooling.index > ts("2025-01-01 09:00")) & (cooling.index < ts("2025-01-01 10:30"))).any()
    day = a.cooling_per_day(cooling).iloc[0]
    assert day["taps"] == 1
    assert day["standby_k_per_h"] == pytest.approx(0.4, abs=0.02)
    assert day["tap_k"] == pytest.approx(8.0, abs=0.1)


def test_boiler_cooling_counts_a_tap_that_starts_a_charge():
    idx = pd.date_range(ts("2025-01-01 06:00"), ts("2025-01-01 09:00"), freq="1min", inclusive="left")
    top = pd.Series(50.0, index=idx)
    top[idx >= ts("2025-01-01 07:03")] = 41.0  # a shower ...
    top[idx >= ts("2025-01-01 07:05")] = 42.0  # ... and the charge starts two minutes later
    charging = pd.DataFrame({"start": [ts("2025-01-01 07:05")], "end": [ts("2025-01-01 07:45")]})
    cooling = a.boiler_cooling(top, charging)
    taps = cooling[cooling["kind"] == a.TAPPING]
    assert len(taps) == 1 and taps["drop"].iloc[0] == pytest.approx(9.0)


def test_boiler_cooling_counts_a_tap_between_the_last_sample_and_the_charge():
    idx = pd.date_range(ts("2025-01-01 06:00"), ts("2025-01-01 09:00"), freq="1min", inclusive="left")
    top = pd.Series(50.0, index=idx)
    top[idx >= ts("2025-01-01 07:01")] = 41.0  # shower and charge start between two samples
    top[idx >= ts("2025-01-01 07:02")] = 41.5
    charging = pd.DataFrame({"start": [ts("2025-01-01 07:00:30")], "end": [ts("2025-01-01 07:45")]})
    taps = a.boiler_cooling(top, charging).query("kind == @a.TAPPING")
    assert len(taps) == 1 and taps["drop"].iloc[0] == pytest.approx(9.0)


def test_boiler_cooling_counts_a_sudden_drop_during_a_charge():
    idx = pd.date_range(ts("2025-01-01 06:00"), ts("2025-01-01 08:00"), freq="1min", inclusive="left")
    top = pd.Series([45.0 + 0.1 * i for i in range(len(idx))], index=idx)  # charging all along
    top[idx >= ts("2025-01-01 07:00")] -= 8.0  # a shower during the charge
    charging = pd.DataFrame({"start": [ts("2025-01-01 05:00")], "end": [ts("2025-01-01 09:00")]})
    cooling = a.boiler_cooling(top, charging)
    assert len(cooling) == 1
    assert cooling["kind"].iloc[0] == a.TAPPING and cooling["drop"].iloc[0] == pytest.approx(7.9)


def _hourly_days(days: int, outdoor_of_day, indoor_of_day, rooms=("A", "B")):
    idx = pd.date_range("2026-11-01", periods=days * 24, freq="1h", tz="Europe/Amsterdam")
    day = (idx - idx[0]).days
    outdoor = pd.Series([outdoor_of_day(d) for d in day], index=idx)
    indoor = pd.DataFrame({r: [indoor_of_day(d) + i * 0.4 for d in day] for i, r in enumerate(rooms)}, index=idx)
    return indoor, outdoor


def test_daily_indoor_outdoor_keeps_full_heating_days_only():
    indoor, outdoor = _hourly_days(10, lambda d: 18.0 if d == 9 else float(d), lambda d: 20.0)
    indoor.iloc[24:40] = float("nan")  # day 1: only 8 hours of the house
    days = a.daily_indoor_outdoor(indoor, outdoor)
    assert list(days["outdoor"]) == [0.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]  # day 1 too short, day 9 too warm
    assert days["house"].iloc[0] == pytest.approx(20.2) and days["B"].iloc[0] == pytest.approx(20.4)


def test_indoor_slope_needs_enough_days_and_spread():
    indoor, outdoor = _hourly_days(10, lambda d: float(d), lambda d: 18.0 + 0.3 * d)
    days = a.daily_indoor_outdoor(indoor, outdoor)
    assert a.indoor_slope(days) == pytest.approx(0.3)
    assert a.indoor_slope(days.head(5)) is None  # too few days
    narrow, out2 = _hourly_days(10, lambda d: 5.0 + d * 0.2, lambda d: 20.0)
    assert a.indoor_slope(a.daily_indoor_outdoor(narrow, out2)) is None  # outdoor spread under 4 K


@pytest.mark.parametrize(
    ("slope", "mean", "kind"),
    [
        (None, 20.0, "unknown"),
        (0.3, 20.0, "flat"),
        (-0.3, 20.0, "steep"),
        (0.0, 21.5, "high"),
        (0.05, 18.9, "low"),
        (-0.05, 20.3, "ok"),
    ],
)
def test_curve_verdict(slope, mean, kind):
    got, text = a.curve_verdict(slope, mean, 20.0)
    assert got == kind and text
    if kind == "flat":
        assert "3,0 °C kouder binnen" in text
    if kind == "high":
        assert "1,5 °C boven" in text


def test_degree_days_count_only_below_the_base():
    out = a.degree_days(pd.Series([20.0, 18.0, 8.0, -2.0]))
    assert out.tolist() == [0.0, 0.0, 10.0, 20.0]


def test_before_after_compares_per_degree_day_without_the_day_of_the_change():
    idx = pd.date_range("2026-12-01", periods=15, freq="D", tz="Europe/Amsterdam")
    days = pd.DataFrame(
        {
            "outdoor_mean": [8.0] * 7 + [0.0] + [3.0] * 7,  # colder after the change
            "kwh": [10.0] * 7 + [99.0] + [15.0] * 7,
            "compressor_h": [5.0] * 15,
            "starts": [10.0] * 15,
            "coverage": [1.0] * 15,
        },
        index=idx,
    )
    days.loc[idx[2], "coverage"] = 0.5  # a day with gaps does not count
    out = a.before_after(days, idx[7] + pd.Timedelta(hours=14), n_days=7)
    assert out.loc["days", "before"] == 6 and out.loc["days", "after"] == 7
    assert out.loc["kwh_per_day", "after"] == pytest.approx(15.0)
    # 10 kWh at 10 degree days before, 15 kWh at 15 after: the same per degree day.
    assert out.loc["kwh_per_degree_day", "before"] == pytest.approx(1.0)
    assert out.loc["kwh_per_degree_day", "change"] == pytest.approx(0.0)
    assert out.loc["minutes_per_start", "after"] == pytest.approx(30.0)
    assert np.isnan(out.loc["aux_h_per_day", "before"])


def test_period_figures_shares_lift_and_estimated_aux_energy():
    idx = pd.date_range("2026-12-01", periods=2, freq="D", tz="Europe/Amsterdam")
    days = pd.DataFrame(
        {
            "outdoor_mean": [8.0, 8.0],
            "kwh": [20.0, 20.0],
            "kwh_dhw": [4.0, 4.0],
            "compressor_h": [10.0, 10.0],
            "compressor_dhw_h": [2.0, 2.0],
            "aux_h": [0.0, 1.0],
            "aux_step_h": [0.0, 2.0],
            "runs": [5.0, 5.0],
            "short_runs": [1.0, 0.0],
            "defrost_h": [0.5, 0.5],
            "supply_heating_mean": [33.0, 38.0],
        },
        index=idx,
    )
    f = a.period_figures(days, base=18.0, aux_step_kw=3.0)
    assert f["kwh_heat_per_degree_day"] == pytest.approx(32 / 20)
    assert f["dhw_share"] == pytest.approx(0.2)
    assert f["aux_share_energy"] == pytest.approx(6 / 40)
    assert f["short_run_share"] == pytest.approx(0.1)
    assert f["defrost_share"] == pytest.approx(0.05)
    assert f["lift"] == pytest.approx(27.5)  # equal heating hours each day
    assert np.isnan(a.period_figures(days)["aux_share_energy"])  # no kW per step: no estimate


def test_per_week_needs_enough_complete_days():
    idx = pd.date_range("2026-11-30", periods=14, freq="D", tz="Europe/Amsterdam")  # two whole weeks from Monday
    days = pd.DataFrame({"outdoor_mean": 5.0, "kwh": 26.0, "coverage": 1.0}, index=idx)
    days.loc[idx[7:11], "coverage"] = 0.2  # the second week has only three complete days
    weeks = a.per_week(days)
    assert list(weeks.index) == [idx[0]]
    assert weeks["kwh_per_degree_day"].iloc[0] == pytest.approx(2.0)


def test_energy_signature_finds_the_slope_over_heating_days():
    outdoor = pd.Series([-2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 20.0])
    kwh = 30 - 1.5 * outdoor
    kwh.iloc[-1] = 3.0  # a summer day: left out
    slope, at_limit = a.energy_signature(outdoor, kwh)
    assert slope == pytest.approx(-1.5) and at_limit == pytest.approx(30 - 1.5 * a.HEATING_SEASON_MAX)
    assert a.energy_signature(outdoor[:3], kwh[:3]) is None


def test_hours_below_per_day():
    idx = pd.date_range("2026-12-01 00:00", periods=6 * 60, freq="60s", tz="Europe/Amsterdam")
    dm = pd.Series(-100.0, index=idx).where(idx.hour < 2, -700.0)
    out = a.hours_below_per_day(dm, -600, 600)
    assert out.iloc[0] == pytest.approx(4.0, abs=0.02)


def test_counter_per_day_ignores_a_reset():
    idx = pd.date_range("2026-12-01 00:00", periods=6, freq="4h", tz="Europe/Amsterdam")
    counter = pd.Series([100.0, 101.0, 102.0, 5.0, 6.0, 7.0], index=idx)  # meter replaced at 12:00
    assert a.counter_per_day(counter).iloc[0] == pytest.approx(4.0)


def test_seasons_run_from_july_to_june():
    tz = "Europe/Amsterdam"
    assert a.season_start(pd.Timestamp("2027-03-10", tz=tz)) == pd.Timestamp("2026-07-01", tz=tz)
    assert a.season_start(pd.Timestamp("2026-07-01", tz=tz)) == pd.Timestamp("2026-07-01", tz=tz)
    assert a.season_label(pd.Timestamp("2026-07-01", tz=tz)) == "2026/2027"


def test_per_month_and_totals_over_complete_days():
    idx = pd.date_range("2026-10-30", periods=5, freq="D", tz="Europe/Amsterdam")  # across the clock change month
    days = pd.DataFrame(
        {"outdoor_mean": 8.0, "kwh": 20.0, "starts": 4.0, "aux_step_h": 1.0, "coverage": [1, 1, 0.1, 1, 1]},
        index=idx,
    )
    months = a.per_month(days)
    assert [f"{m:%Y-%m-%d %H:%M}" for m in months.index] == ["2026-10-01 00:00", "2026-11-01 00:00"]
    assert months["kwh"].tolist() == [40.0, 40.0]  # the day with gaps does not count
    total = a.totals(days, aux_step_kw=3.0)
    assert total["kwh"] == 80.0 and total["starts"] == 16.0 and total["aux_kwh"] == 12.0

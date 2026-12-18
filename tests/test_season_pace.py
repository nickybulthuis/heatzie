import numpy as np
import pandas as pd
import pytest

from heatzie import analysis as a

TZ = "Europe/Amsterdam"


def days(outdoor: list[float], kwh: list[float], start: str, coverage: list[float] | None = None) -> pd.DataFrame:
    idx = pd.date_range(start, periods=len(outdoor), freq="D", tz=TZ)
    return pd.DataFrame({"outdoor_mean": outdoor, "kwh": kwh, "coverage": coverage or [1.0] * len(outdoor)}, index=idx)


def test_season_to_date_sums_degree_days_and_use_over_complete_days():
    d = days([20.0, 10.0, 8.0, 6.0], [2.0, 10.0, 12.0, 14.0], "2026-09-01", coverage=[1.0, 1.0, 0.5, 1.0])
    run = a.season_to_date(d)
    assert list(run["degree_days"]) == [0.0, 8.0, 20.0]  # the day with gaps drops out of both
    assert list(run["value"]) == [2.0, 12.0, 26.0]
    assert a.season_to_date(d.drop(columns="kwh")).empty


def test_at_degree_days_interpolates_and_skips_summer_days():
    run = a.season_to_date(days([20.0, 20.0, 8.0, 8.0], [2.0, 2.0, 10.0, 10.0], "2026-08-30"))
    assert a.at_degree_days(run, 0.0) == 0.0
    assert a.at_degree_days(run, 5.0) == pytest.approx(4.0 + 10.0 * 5 / 10)  # halfway the first cold day
    assert a.at_degree_days(run, 20.0) == pytest.approx(24.0)
    assert np.isnan(a.at_degree_days(run, 21.0))  # that season never got that cold
    assert np.isnan(a.at_degree_days(a.season_to_date(pd.DataFrame()), 1.0))


def line(outdoor, slope=-1.5, at_limit=4.0):
    return [max(at_limit + slope * (min(x, a.HEATING_SEASON_MAX) - a.HEATING_SEASON_MAX), 0.0) for x in outdoor]


def test_forecast_reads_this_seasons_line_at_last_seasons_weather():
    today = pd.Timestamp("2027-06-21", tz=TZ)  # ten days left in the season
    out = [-2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0]
    season = days(out, line(out), "2027-06-01")  # an odd June, but it gives a line
    previous = days([5.0] * 10, [99.0] * 10, "2026-06-21")  # only the weather counts
    f = a.season_forecast(season, previous, today)
    assert f["so_far"] == pytest.approx(sum(line(out)))
    assert f["rest_days"] == 10
    assert f["rest"] == pytest.approx(10 * line([5.0])[0])
    assert f["total"] == pytest.approx(f["so_far"] + f["rest"])
    assert f["missing"] == (today - a.season_start(today)).days - len(out)


def test_no_forecast_without_a_line_or_enough_weather_last_season():
    today = pd.Timestamp("2027-06-21", tz=TZ)
    out = [-2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0]
    season = days(out, line(out), "2027-06-01")
    assert a.season_forecast(season, days([5.0] * 7, [1.0] * 7, "2026-06-21"), today) is None  # 7 of 10 days
    assert (
        a.season_forecast(days([5.0] * 8, [9.0] * 8, "2027-06-01"), days([5.0] * 10, [1.0] * 10, "2026-06-21"), today)
        is None
    )

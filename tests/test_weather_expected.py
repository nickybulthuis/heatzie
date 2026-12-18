import numpy as np
import pandas as pd
import pytest

from heatzie import analysis as a

TZ = "Europe/Amsterdam"


def days(outdoor: list[float], kwh: list[float], start: str = "2026-11-01") -> pd.DataFrame:
    idx = pd.date_range(start, periods=len(outdoor), freq="D", tz=TZ)
    return pd.DataFrame({"outdoor_mean": outdoor, "kwh": kwh, "coverage": 1.0}, index=idx)


def line(outdoor: list[float], slope: float = -1.5, at_limit: float = 4.0) -> list[float]:
    return [max(at_limit + slope * (min(x, a.HEATING_SEASON_MAX) - a.HEATING_SEASON_MAX), 0.0) for x in outdoor]


REF_OUT = [-2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0]


def test_signature_value_is_flat_above_the_heating_limit_and_never_negative():
    fit = (-1.5, 4.0)
    assert a.signature_value(fit, 5.0) == pytest.approx(4.0 + 15.0)
    assert a.signature_value(fit, 25.0) == pytest.approx(4.0)
    assert a.signature_value((1.0, 1.0), -10.0) == 0.0
    s = a.signature_value(fit, pd.Series([5.0, 25.0]))
    assert list(s) == pytest.approx([19.0, 4.0])


def test_same_behaviour_in_other_weather_is_as_expected():
    reference = days(REF_OUT, line(REF_OUT))
    colder = [-1.0, 1.0, 3.0]  # colder days than the reference on average, same installation
    r = a.weather_expected(reference, days(colder, line(colder), "2026-12-01"))
    assert r["change"] == pytest.approx(0.0, abs=1e-9)
    assert r["expected"] == pytest.approx(sum(line(colder)))
    assert r["days"] == 3 and r["reference_days"] == len(REF_OUT) and r["outside"] == 0


def test_using_less_than_the_line_shows_as_a_saving():
    reference = days(REF_OUT, line(REF_OUT))
    now_out = [3.0, 5.0, 7.0]
    r = a.weather_expected(reference, days(now_out, [0.9 * v for v in line(now_out)], "2026-12-01"))
    assert r["change"] == pytest.approx(-0.1)
    assert r["slope"] == pytest.approx(-1.5)


def test_a_fixed_hot_water_part_is_not_divided_by_the_cold():
    # Per degree day a mild week looks worse because hot water stays; against the line it is the same.
    reference = days(REF_OUT, line(REF_OUT, at_limit=6.0))
    mild = [11.0, 12.0, 13.0]
    r = a.weather_expected(reference, days(mild, line(mild, at_limit=6.0), "2026-12-01"))
    assert r["change"] == pytest.approx(0.0, abs=1e-9)
    per_dd_ref = sum(line(REF_OUT, at_limit=6.0)) / a.degree_days(pd.Series(REF_OUT)).sum()
    per_dd_mild = sum(line(mild, at_limit=6.0)) / a.degree_days(pd.Series(mild)).sum()
    assert per_dd_mild > per_dd_ref * 1.05


def test_days_far_outside_the_reference_are_counted():
    reference = days(REF_OUT, line(REF_OUT))
    now_out = [-8.0, 4.0, 14.5, 20.0]
    r = a.weather_expected(reference, days(now_out, line(now_out), "2026-12-01"))
    # -8 °C is 6 K colder than any reference day, 14.5 °C 2.5 K warmer; 20 °C is above the limit, where it is flat.
    assert r["outside"] == 2


def test_no_line_without_enough_spread_or_days_or_figures():
    flat = days([5.0] * 10, [10.0] * 10)
    assert a.weather_expected(flat, days([4.0], [11.0])) is None
    assert a.weather_expected(days(REF_OUT[:5], line(REF_OUT[:5])), days([4.0], [11.0])) is None
    reference = days(REF_OUT, line(REF_OUT))
    assert a.weather_expected(reference, days([4.0], [np.nan])) is None
    assert a.weather_expected(reference.drop(columns="kwh"), days([4.0], [1.0])) is None
    hours = reference.rename(columns={"kwh": "compressor_h"})
    assert a.weather_expected(hours, days([4.0], [1.0]).rename(columns={"kwh": "compressor_h"}), "compressor_h")

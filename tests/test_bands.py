import numpy as np
import pandas as pd
import pytest

from heatzie import analysis as a

TZ = "Europe/Amsterdam"


def days(rows: list[dict], start: str = "2026-11-01") -> pd.DataFrame:
    idx = pd.date_range(start, periods=len(rows), freq="D", tz=TZ)
    df = pd.DataFrame(rows, index=idx)
    df["coverage"] = df["coverage"].fillna(1.0) if "coverage" in df else 1.0
    return df


def day(outdoor: float, **kw) -> dict:
    return {"outdoor_mean": outdoor, "kwh": 10.0, "compressor_h": 10.0, "starts": 5.0, "runs": 5.0, **kw}


def test_per_band_puts_days_in_their_band_and_keeps_empty_bands():
    out = a.per_band(days([day(-5.0), day(0.0), day(1.9), day(2.0), day(14.0), day(18.0)]))
    assert list(out.index) == [label for label, _, _ in a.OUTDOOR_BANDS]
    assert list(out["days"]) == [1, 2, 1, 0, 1]  # 18 °C is above the heating limit
    assert np.isnan(out.loc["6 tot 10 °C", "kwh_per_day"])
    assert out.loc["−2 tot 2 °C", "minutes_per_start"] == pytest.approx(120.0)


def test_per_band_skips_days_with_gaps():
    out = a.per_band(days([day(0.0), day(0.5, coverage=0.5)]))
    assert out.loc["−2 tot 2 °C", "days"] == 1


def test_log_cop_is_heat_over_compressor_plus_additional_heat():
    d = days([day(0.0, log_heat_kwh=30.0, log_kwh=9.0, log_aux_kwh=1.0), day(1.0, log_heat_kwh=32.0, log_kwh=8.0)])
    assert a.log_cop(d) == pytest.approx(62.0 / 18.0)
    assert np.isnan(a.log_cop(days([day(0.0)])))
    assert a.per_band(d).loc["−2 tot 2 °C", "log_cop"] == pytest.approx(62.0 / 18.0)


def test_band_change_is_relative_except_temperatures_and_needs_days_on_both_sides():
    before = a.per_band(days([day(0.0, supply_heating_mean=35.0), day(1.0, supply_heating_mean=35.0), day(4.0)]))
    now = a.per_band(
        days(
            [
                day(0.0, kwh=9.0, supply_heating_mean=33.5),
                day(1.0, kwh=9.0, supply_heating_mean=33.5),
                day(3.0),
                day(4.0),
            ],
            "2026-12-01",
        )
    )
    change = a.band_change(now, before)
    assert change.loc["−2 tot 2 °C", "kwh_per_day"] == pytest.approx(-0.1)
    assert change.loc["−2 tot 2 °C", "supply_heating_mean"] == pytest.approx(-1.5)  # in K, not %
    assert change.loc["2 tot 6 °C"].isna().all()  # only one day before in this band
    assert "days" not in change

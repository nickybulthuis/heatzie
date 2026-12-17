import math
from pathlib import Path

import pytest

from heatzie.profiles.model import ProfileError, load_profiles, merge_profiles
from heatzie.refrigerant import saturation_pressure, saturation_temp

PROFILES = Path(__file__).parent.parent / "profiles"


def test_r290_table_points_and_interpolation():
    # Rows of the table (CoolProp, bar absolute): 0 °C at 4.745 bar, 40 °C at 13.694 bar.
    assert saturation_temp("R290", 4.745, gauge=False) == pytest.approx(0.0)
    assert saturation_temp("R290", 13.694 - 1.01325, gauge=True) == pytest.approx(40.0)
    # A live S2060-6: BP4 8.8 bar(g) condenses at about 26 °C, BP8 3.8 bar(g) evaporates at about 0.4 °C.
    assert saturation_temp("R290", 8.8, gauge=True) == pytest.approx(26.15, abs=0.05)
    assert saturation_temp("R290", 3.8, gauge=True) == pytest.approx(0.45, abs=0.05)


def test_outside_the_table_and_unknown_refrigerant():
    assert math.isnan(saturation_temp("R290", 40.0, gauge=False))
    assert saturation_temp("R32", 10.0, gauge=False) is None


def test_pressure_is_the_inverse():
    for t in (-12.5, 0.0, 33.3, 55.0):
        assert saturation_temp("R290", saturation_pressure("R290", t, True), True) == pytest.approx(t)


def test_s2060_profile_names_its_refrigerant():
    profile = load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILES, include_user=False)
    assert profile.refrigerant is not None
    assert (profile.refrigerant.name, profile.refrigerant.pressure) == ("R290", "gauge")


def test_unknown_refrigerant_in_a_profile_is_refused(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text(
        "profile: {id: t/p, name: p, driver: modbus_tcp, refrigerant: {name: R999, pressure: gauge}}\nregisters: []\n"
    )
    with pytest.raises((ProfileError, ValueError)):
        merge_profiles([f])

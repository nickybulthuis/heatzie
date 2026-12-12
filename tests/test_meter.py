import json
from pathlib import Path

import pandas as pd
import pytest

from heatzie import daily
from heatzie.collector.meter import METER_PROFILE, HomeWizardMeter, Sources
from heatzie.collector.service import load_profile
from heatzie.config import Settings

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
ANSWER = {"wifi_strength": 80, "total_power_import_kwh": 1234.567, "active_power_w": 812.4, "active_voltage_v": 231}


class Clock:
    t = 0.0

    def __call__(self) -> float:
        return self.t


def test_homewizard_meter_reads_fields_once_per_poll():
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        return json.dumps(ANSWER).encode()

    clock = Clock()
    meter = HomeWizardMeter("http://192.0.2.10/", fetch=fetch, clock=clock)
    assert meter.value("active_power_w") == 812.4
    assert meter.value("total_power_import_kwh") == 1234.567
    assert calls == ["http://192.0.2.10/api/v1/data"]  # both from one answer
    clock.t += 10
    meter.value("active_power_w")
    assert len(calls) == 2 and meter.status() == "ok"


def test_homewizard_meter_adds_tariff_totals_on_old_firmware_and_survives_errors():
    answers = [
        json.dumps({"total_power_import_t1_kwh": 100.0, "total_power_import_t2_kwh": 50.5}).encode(),
        OSError("timed out"),
    ]

    def fetch(url, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    clock = Clock()
    meter = HomeWizardMeter("192.0.2.10", fetch=fetch, clock=clock)
    assert meter.value("total_power_import_kwh") == 150.5
    clock.t += 10
    assert meter.value("active_power_w") is None
    assert meter.status() == "error: timed out"


def test_meter_registers_go_to_the_meter_and_room_sensors_to_mqtt():
    profile = load_profile(
        Settings.from_env({"HOMEWIZARD_HOST": "192.0.2.10", "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)})
    )
    assert METER_PROFILE in profile.profile_ids
    power = profile.by_role("meter_power")[0]
    assert power.is_meter and power.is_mqtt

    class Rooms:
        name = "mqtt"

        def value(self, reg):
            return 20.5

    class Meter:
        def value(self, key):
            return {"active_power_w": 700.0}.get(key)

    sources = Sources(Rooms(), Meter())
    assert sources.value(power) == 700.0
    assert sources.value(profile.by_role("meter_energy")[0]) is None
    room = power.model_copy(update={"device": "Woonkamer", "key": "temperature"})
    assert sources.value(room) == 20.5


def test_no_meter_profile_without_a_meter():
    profile = load_profile(Settings.from_env({"NIBE_HOST": "192.0.2.1", "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}))
    assert METER_PROFILE not in profile.profile_ids


def test_day_summary_takes_kwh_from_the_meter_total():
    tz = "Europe/Amsterdam"
    idx = pd.date_range(pd.Timestamp("2026-12-01", tz=tz), pd.Timestamp("2026-12-02 23:59", tz=tz), freq="60s")
    df = pd.DataFrame(
        {
            "electric_power": 500.0,  # the pump's own register says 12 kWh a day
            "meter_power": 1000.0,
            "meter_energy": 1000 + (idx - idx[0]).total_seconds() / 3600 * 1.0,  # 24 kWh a day
        },
        index=idx,
    )
    out = daily.summarize(df, {}, idx[0], idx[0] + pd.DateOffset(days=2), 600)
    assert out["kwh"].iloc[1] == pytest.approx(24.0, abs=0.05)


def test_settings_read_meter_and_tariff():
    s = Settings.from_env({"HOMEWIZARD_HOST": " 192.0.2.10 ", "HEATZIE_TARIFF": "0.27"})
    assert s.meter_host == "192.0.2.10" and s.tariff_eur_kwh == 0.27
    assert Settings.from_env({"HEATZIE_TARIFF": ""}).tariff_eur_kwh is None

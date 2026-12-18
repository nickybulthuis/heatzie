import itertools
from pathlib import Path

import pytest

from heatzie.collector.drivers.base import DriverError
from heatzie.collector.drivers.simulator import PRIO_HEAT, PRIO_HW, SG_BLOCK, Simulation, SimulatorDriver
from heatzie.collector.probe import FOUND, NOT_FOUND, probe
from heatzie.collector.service import Collector
from heatzie.config import Settings
from heatzie.db.store import Store
from heatzie.profiles import Function, load_profiles

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
START = 1_765_000_000  # fixed epoch for reproducible runs


@pytest.fixture(scope="module")
def profile():
    return load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILE_DIR, include_user=False)


class FakeClock:
    def __init__(self, t: float = START):
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_simulation_over_two_days_behaves_like_a_heat_pump():
    sim = Simulation(start=START)
    s = sim.state
    starts0 = s.compressor_starts
    seen = {"heat": 0, "hw": 0, "aux": 0, "block": 0}
    dm_min, dm_max, outdoor = 0.0, -1e9, []
    for _ in range(int(2 * 86400 / 10)):
        sim.step(10)
        seen["heat"] += s.priority == PRIO_HEAT
        seen["hw"] += s.priority == PRIO_HW
        seen["aux"] += s.aux_steps > 0
        seen["block"] += s.sg_state == SG_BLOCK
        dm_min, dm_max = min(dm_min, s.degree_minutes), max(dm_max, s.degree_minutes)
        outdoor.append(s.outdoor)
        assert -3000 <= s.degree_minutes <= 100
        assert 15 < s.supply < 70
        assert 30 < s.dhw_top < 65
        if s.sg_state == SG_BLOCK:
            assert s.compressor_hz == 0
    assert seen["heat"] and seen["hw"] and seen["block"]
    assert s.compressor_starts > starts0 + 4  # it cycles
    assert dm_min <= -60 < dm_max  # reaches the start threshold and recovers
    assert max(outdoor) - min(outdoor) > 6  # daily curve


def test_simulator_driver_answers_at_profile_addresses(profile):
    clock = FakeClock()
    driver = SimulatorDriver(profile, clock=clock)
    outdoor = profile.by_id()["bt1_outdoor"]
    words = driver.read(Function.INPUT, outdoor.address, 1)
    assert len(words) == 1
    with pytest.raises(DriverError) as exc:
        driver.read(Function.INPUT, 9999, 1)
    assert exc.value.permanent


def test_simulator_time_runs_with_speed(profile):
    clock = FakeClock()
    driver = SimulatorDriver(profile, speed=60, clock=clock)
    t0 = driver.sim.state.sim_time
    clock.t += 60
    driver.read(Function.INPUT, profile.by_id()["bt1_outdoor"].address, 1)
    assert driver.sim.state.sim_time - t0 == pytest.approx(3600, abs=10)


def test_probe_with_simulator(profile):
    rows = {r.id: r for r in probe(SimulatorDriver(profile, clock=FakeClock()), profile)}
    assert rows["bt1_outdoor"].status == FOUND
    assert rows["degree_minutes"].status == FOUND
    assert rows["degree_minutes"].raw is not None and len(rows["degree_minutes"].raw) == 2
    assert rows["current_be1"].status == NOT_FOUND  # simulated installation has no current sensors
    assert -50 < rows["bt1_outdoor"].value < 50


def test_collector_probe_and_poll(tmp_path, profile):
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))
    collector.run_probe()
    assert "current_be1" not in {r.id for r in collector.active}
    n = collector.poll_once()
    assert n == len(collector.active)
    latest = store.latest()
    assert set(latest) == {r.id for r in collector.active}
    meta = store.meta()
    assert meta["source"] == "simulator" and meta["status"] == "ok"
    assert {r.status for r in store.probe_results()} == {FOUND, NOT_FOUND}


def test_collector_logs_only_state_changes(tmp_path, profile):
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    clock = FakeClock()
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=clock))
    collector.run_probe()
    for _ in range(240):  # four simulated hours, one poll per minute
        clock.t += 60
        collector.poll_once(ts=int(clock.t))
    changes = store.changes(["priority", "sg_ready_state", "bt1_outdoor"], 0, int(clock.t) + 1)
    ids = {rid for _, rid, _ in changes}
    assert "bt1_outdoor" not in ids  # measurements are not states
    assert "priority" in ids
    prio = [v for _, rid, v in changes if rid == "priority"]
    assert all(a != b for a, b in itertools.pairwise(prio))  # only real changes are stored


def test_probe_request_from_ui(tmp_path, profile):
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))
    collector.run_probe()
    assert not collector.probe_requested()
    store.set_meta(probe_requested=collector._last_probe + 1)
    assert collector.probe_requested()


def test_backfill_simulation(tmp_path):
    from heatzie.collector.service import backfill_simulation

    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    polls = backfill_simulation(settings, days=0.25, step_s=300)
    assert polls == 72
    store = Store(settings.db_path)
    assert store.latest()
    assert store.last_changes()


def test_profile_reload_request(tmp_path):
    import shutil

    import yaml

    pdir = tmp_path / "profiles"
    shutil.copytree(PROFILE_DIR, pdir, ignore=shutil.ignore_patterns("user"))
    (pdir / "user").mkdir()
    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(pdir)}
    )
    profile = load_profiles(settings.profiles, pdir)
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))
    collector.run_probe()
    (pdir / "user" / "fix.yaml").write_text(
        yaml.safe_dump(
            {"profile": {"id": "user/fix", "name": "fix"}, "registers": [{"id": "bt63_add_supply", "disabled": True}]}
        )
    )
    store.set_meta(profile_reload_requested=collector._last_probe + 1)
    assert collector.reload_requested()
    assert collector.probe_requested()
    assert "bt63_add_supply" in collector.profile.by_id()  # asking does not reload
    collector._pause = lambda seconds: collector.stop()  # one loop iteration
    collector.run()
    assert "bt63_add_supply" not in collector.profile.by_id()
    assert "bt63_add_supply" not in {r.id for r in store.probe_results()}


def test_defrost_estimate_agrees_with_register(tmp_path):
    """The supply-below-return estimate should find roughly the defrosts the simulated register reports."""
    import pandas as pd

    from heatzie import analysis as a
    from heatzie.collector.service import backfill_simulation

    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    # The simulated weather swings over nine days; end in its coldest part so there are defrosts.
    cold_end = (2300 * 9 + 7.5) * 86400
    backfill_simulation(settings, days=2, step_s=30, end=cold_end)
    store = Store(settings.db_path)
    rows = store.changes(["eb101_defrosting"], 0, int(cold_end) + 1)
    exact = sum(1 for _, _, v in rows if v == 1)
    samples = pd.DataFrame(
        store.series(["bt25_supply", "bt71_return", "eb101_compressor_hz"], 0, int(cold_end) + 1),
        columns=["ts", "id", "value"],
    ).pivot_table(index="ts", columns="id", values="value")
    samples.index = pd.to_datetime(samples.index, unit="s", utc=True)
    samples = samples.rename(
        columns={"bt25_supply": "supply_temp", "bt71_return": "return_temp", "eb101_compressor_hz": "compressor_hz"}
    )
    estimated = len(a.estimate_defrosts(samples, max_gap_s=90))
    assert exact > 0
    assert abs(estimated - exact) <= max(2, exact // 5)


def test_fresh_simulator_defrosts_soon_in_cold_weather():
    sim = Simulation(start=(2300 * 9 + 7.5) * 86400)  # cold part of the simulated weather
    sim.state.degree_minutes = -100  # heating demand, so the compressor runs
    seen = False
    for _ in range(int(20 * 60 / 10)):  # 20 minutes
        sim.step(10)
        seen = seen or sim.state.defrosting
    assert sim.state.outdoor < 5 and seen


def test_collector_keeps_running_after_an_unexpected_error(tmp_path, profile):
    """A bug or a locked database must not end the loop (under ``heatzie run`` that stops the UI too)."""
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    sim = SimulatorDriver(profile, clock=FakeClock())

    class FlakyDriver:
        name = sim.name
        reads = 0

        def connect(self) -> None:
            sim.connect()

        def close(self) -> None:
            sim.close()

        def read(self, function, address, count):
            self.reads += 1
            if self.reads == 1:
                raise RuntimeError("unexpected")
            if self.reads > 1 + 2 * len(profile.registers):  # one probe and one poll after the error
                collector.stop()
            return sim.read(function, address, count)

    collector = Collector(settings, profile, store, FlakyDriver())
    collector._pause = lambda seconds: None
    collector.run()
    assert store.meta()["status"] == "ok"
    assert store.latest()


@pytest.mark.parametrize("key", ["settings_saved_at", "probe_requested", "profile_reload_requested"])
def test_pending_wakes_up_for_each_ui_request(tmp_path, profile, key):
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))
    collector.run_probe()
    assert not collector.pending()
    store.set_meta(**{key: collector._last_probe - 1})  # older than the last probe: nothing to do
    assert collector.pending() is (key == "settings_saved_at")
    store.set_meta(**{key: collector._last_probe + 1})
    assert collector.pending()
    assert not collector.settings_changed() or key == "settings_saved_at"


def test_collector_survives_a_locked_database_outside_the_poll(tmp_path, profile):
    """The settings check and the wait between polls read the database too."""
    import sqlite3

    class LockedStore(Store):
        locked_reads = 0

        def meta(self):
            if self.locked_reads:
                self.locked_reads -= 1
                raise sqlite3.OperationalError("database is locked")
            return super().meta()

    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = LockedStore(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))
    store.locked_reads = 3  # settings check, then the wait in the error handler, then the settings check again

    def one_tick(seconds: float) -> None:
        collector.pending()
        if Store.meta(store).get("status") == "ok":  # the test's own read, not subject to the lock
            collector.stop()

    collector._pause = one_tick
    collector.run()
    assert store.meta()["status"] == "ok"


def test_pending_is_false_while_the_database_is_locked(tmp_path, profile, monkeypatch):
    import sqlite3

    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile, clock=FakeClock()))

    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "meta", locked)
    assert collector.pending() is False


def test_backfill_records_events_that_outlive_the_raw_samples(tmp_path):
    from heatzie import events as ev
    from heatzie.collector.service import backfill_simulation

    settings = Settings.from_env(
        {
            "HEATZIE_SIMULATE": "true",
            "HEATZIE_DATA_DIR": str(tmp_path),
            "HEATZIE_PROFILE_DIR": str(PROFILE_DIR),
            "HEATZIE_RAW_RETENTION_DAYS": "0.5",
        }
    )
    # A fixed, mild stretch of the simulated weather (which swings over nine days): the compressor cycles
    # there. In cold weather it may run for days on end, and no run would end before the raw window.
    mild_end = (2300 * 9 + 3.0) * 86400
    backfill_simulation(settings, days=1.5, step_s=60, end=mild_end)
    store = Store(settings.db_path)
    oldest = store.oldest_raw()
    runs = store.events(ev.COMPRESSOR_RUN, 0)
    charges = store.events(ev.DHW_CHARGE, 0)
    assert any(start < oldest for start, _, _ in runs), "runs from before the raw window are kept"
    assert charges and all(d["charge_end"] > d["charge_start"] for _, _, d in charges)


def test_simulator_adds_example_rooms_and_records_them(tmp_path):
    from heatzie.collector.service import backfill_simulation, load_profile

    settings = Settings.from_env(
        {"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    profile = load_profile(settings)
    assert {r.room for r in profile.mqtt_registers if not r.is_meter} == {"Woonkamer", "Slaapkamer", "Badkamer"}
    backfill_simulation(settings, days=0.5, step_s=300)
    store = Store(settings.db_path)
    latest = store.latest()
    temp = latest["room_woonkamer_temp"][1]
    humidity = latest["room_badkamer_humidity"][1]
    assert 15 < temp < 25 and 30 <= humidity <= 75
    assert latest["room_slaapkamer_temp"][1] < temp
    assert {r.id: r.status for r in store.probe_results()}["room_woonkamer_temp"] == "found"
    assert set(store.meta()["rooms_devices"]) == {"Woonkamer", "Slaapkamer", "Badkamer"}


class _Down:
    name = "modbus_tcp"

    def connect(self):
        raise DriverError("cannot connect")

    def close(self):
        pass

    def read(self, *args):
        raise DriverError("cannot connect")


def _cache_rooms():
    from heatzie.collector.mqtt import DeviceCache

    class Rooms(DeviceCache):
        name = "mqtt"

        def connect(self):
            pass

        def close(self):
            pass

        def status(self):
            return "verbonden"

    return Rooms(max_age_s=600)


@pytest.mark.parametrize("pump", ["unreachable", "not configured"])
def test_devices_reach_the_settings_page_before_any_sensor_is_picked(tmp_path, pump):
    rooms = _cache_rooms()
    rooms.handle("zigbee2mqtt", "zigbee2mqtt/eetkamer/temp_hum", b'{"temperature": 20.4, "humidity": 55}')
    env = {"HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    if pump == "unreachable":
        env["NIBE_HOST"] = "pump.invalid"
    settings = Settings.from_env(env)
    profile = load_profiles(["nibe/smo_s40"], PROFILE_DIR)  # no room sensors picked yet
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, _Down() if pump == "unreachable" else None, rooms=rooms)
    collector._pause = lambda seconds: collector.stop()  # one loop iteration
    collector.run()
    meta = store.meta()
    assert meta["rooms_devices"]["eetkamer/temp_hum"]["keys"] == ["humidity", "temperature"]
    assert meta["rooms_status"] == "verbonden"


def test_rooms_are_measured_while_the_pump_is_unreachable(tmp_path):
    from heatzie.collector.mqtt import DeviceCache
    from heatzie.collector.service import EXAMPLE_ROOMS

    class Down:
        name = "modbus_tcp"

        def connect(self):
            raise DriverError("cannot connect")

        def close(self):
            pass

        def read(self, *args):
            raise DriverError("cannot connect")

    class Rooms(DeviceCache):
        name = "zigbee2mqtt"

        def connect(self):
            pass

        def close(self):
            pass

        def status(self):
            return "verbonden"

    rooms = Rooms(max_age_s=600)
    rooms.handle("zigbee2mqtt", "zigbee2mqtt/Woonkamer", b'{"temperature": 21.5, "humidity": 50}')
    settings = Settings.from_env(
        {"NIBE_HOST": "pump.invalid", "HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)}
    )
    profile = load_profiles(["nibe/smo_s40", EXAMPLE_ROOMS], PROFILE_DIR)
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, Down(), rooms=rooms)
    collector._pause = lambda seconds: collector.stop()  # one loop iteration
    collector.run()
    latest = store.latest()
    assert latest["room_woonkamer_temp"][1] == 21.5
    assert "room_slaapkamer_temp" not in latest  # no message from that sensor: nothing stored
    assert store.meta()["status"].startswith("error")


def test_collector_logs_changes_and_a_summary(tmp_path, profile, caplog):
    import logging

    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    collector = Collector(settings, profile, store, SimulatorDriver(profile))
    with caplog.at_level(logging.INFO, logger="heatzie.collector.service"):
        collector.run_probe()
        collector.poll_once(ts=1000)
        priority = next(r for r in collector.active if r.role == "priority")
        collector._last_state[priority.id] = 99.0  # pretend it was something else before
        collector.poll_once(ts=1030)  # within five minutes: no second summary
    messages = [r.getMessage() for r in caplog.records]
    assert messages[0].startswith("probe: ")
    assert sum(m.startswith("now: ") for m in messages) == 1
    assert any(m.startswith("now: priority ") and "degree_minutes" in m for m in messages)
    assert [m for m in messages if m.startswith("change: ")] == [
        f"change: {priority.name} onbekend (99) -> {priority.enum[int(store.latest()[priority.id][1])]}"
    ]


def test_log_level_from_environment():
    import logging

    from heatzie.cli import log_level

    assert log_level(None) == logging.INFO
    assert log_level("debug") == logging.DEBUG
    assert log_level(" Warning ") == logging.WARNING
    assert log_level("chatty") == logging.INFO


def test_saved_room_sensors_are_picked_up_without_a_heat_pump(tmp_path, monkeypatch):
    """Without NIBE_HOST the collector must still reload the profile when the settings page saves sensors."""
    import time

    from heatzie.collector import service
    from heatzie.collector.service import EXAMPLE_ROOMS

    rooms = _cache_rooms()
    rooms.handle("zigbee2mqtt", "zigbee2mqtt/Woonkamer", b'{"temperature": 21.5, "humidity": 50}')
    settings = Settings.from_env({"HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)})
    store = Store(settings.db_path)
    collector = Collector(settings, load_profiles(["nibe/smo_s40"], PROFILE_DIR), store, None, rooms=rooms)
    with_rooms = load_profiles(["nibe/smo_s40", EXAMPLE_ROOMS], PROFILE_DIR)
    monkeypatch.setattr(service, "load_profile", lambda _settings: with_rooms)
    store.set_meta(profile_reload_requested=time.time())  # what the settings page does on save
    waits = []

    def pause(seconds):
        waits.append(collector.pending())
        collector.stop()

    collector._pause = pause
    collector.run()
    assert collector.profile is with_rooms
    assert waits == [False]  # the request was handled, so the wait does not end at once
    latest = store.latest()
    assert any(latest.get(r.id, (0, None))[1] is not None for r in with_rooms.mqtt_registers)


def test_a_silent_sensor_keeps_its_last_value_as_the_latest(tmp_path):
    """After a restart the cache is empty until a sensor reports again (Zigbee sensors report on change only);
    polling then must not bury the last real value under empty samples."""
    from heatzie.collector.service import EXAMPLE_ROOMS

    settings = Settings.from_env({"HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR)})
    store = Store(settings.db_path)
    profile = load_profiles(["nibe/smo_s40", EXAMPLE_ROOMS], PROFILE_DIR)
    store.insert_samples(1000, [("room_woonkamer_temp", 21.5)])  # stored before the restart
    collector = Collector(settings, profile, store, None, rooms=_cache_rooms())  # nothing heard yet
    assert collector.poll_rooms(ts=2000) == 0
    assert store.latest()["room_woonkamer_temp"] == (1000, 21.5)


def test_settings_are_read_every_ten_minutes_and_every_change_is_logged(tmp_path, profile):
    from heatzie.collector.service import SETTINGS_EVERY_S

    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})
    store = Store(settings.db_path)
    clock = FakeClock()
    driver = SimulatorDriver(profile, clock=clock)
    collector = Collector(settings, profile, store, driver)
    collector.run_probe()
    curve = profile.by_id()["heating_curve_s1"]
    assert curve.is_setting and not profile.by_id()["degree_minutes"].is_setting

    collector.poll_once(ts=int(clock.t))
    first = len(store.series(["heating_curve_s1"], 0))
    for _ in range(SETTINGS_EVERY_S // 60 - 1):  # polls within ten minutes skip the settings
        clock.t += 60
        collector.poll_once(ts=int(clock.t))
    assert len(store.series(["heating_curve_s1"], 0)) == first == 1
    clock.t += 60
    collector.poll_once(ts=int(clock.t))
    assert len(store.series(["heating_curve_s1"], 0)) == 2

    # A changed setting lands in the change log at the next settings read.
    driver.sim.state.heating_curve = 7
    clock.t += SETTINGS_EVERY_S
    collector.poll_once(ts=int(clock.t))
    logged = [v for _, rid, v in store.changes(["heating_curve_s1"], 0, int(clock.t) + 1)]
    assert logged == [6, 7]


def test_simulated_offset_changes_move_the_calculated_supply():
    sim = Simulation(start=START)
    sim.state.outdoor = 0.0
    base = sim.state.supply_target
    sim.state.heating_offset = -1
    assert sim.state.supply_target == pytest.approx(base - 1.5)


def test_simulator_heats_the_boiler_for_the_periodic_increase_once_a_week():
    day0 = (START // 86400 // 7 + 1) * 7 * 86400  # a day number divisible by seven
    sim = Simulation(start=day0 - 86400)
    sim.advance_to(day0 + 4 * 3600)  # 05:00 local, before the morning shower
    assert sim.state.periodic_done_day == day0 // 86400
    assert sim.state.dhw_top >= sim.state.periodic_stop

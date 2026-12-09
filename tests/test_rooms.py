import json
from pathlib import Path

import pytest

from heatzie.collector.mqtt import DeviceCache, number
from heatzie.profiles import Register, merge_profiles
from heatzie.profiles.rooms import RoomSensor, current_sensors, rooms_yaml, slug

BASE = "zigbee2mqtt"


def sensor(device="Woonkamer", key="temperature", factor=1.0) -> Register:
    return Register(id="r", name="r", device=device, key=key, factor=factor, group="rooms")


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_cache_keeps_device_states_and_merges_partial_updates():
    clock = Clock()
    cache = DeviceCache(max_age_s=600, clock=clock)
    assert cache.handle(BASE, "zigbee2mqtt/Woonkamer", json.dumps({"temperature": 20.8, "humidity": 54}).encode())
    assert cache.handle(BASE, "zigbee2mqtt/Woonkamer", b'{"humidity": 55, "battery_low": false}')
    assert cache.value(sensor()) == 20.8
    assert cache.value(sensor(key="humidity")) == 55
    assert cache.value(sensor(key="battery_low")) == 0
    assert cache.value(sensor(key="nope")) is None
    assert cache.devices() == {"Woonkamer": {"keys": ["battery_low", "humidity", "temperature"], "seen": 1000}}


@pytest.mark.parametrize(
    "topic",
    [
        "zigbee2mqtt/bridge/devices",
        "zigbee2mqtt/Woonkamer/set",
        "zigbee2mqtt/Woonkamer/availability",
        "other/Woonkamer",
    ],
)
def test_cache_ignores_topics_that_are_not_device_states(topic):
    cache = DeviceCache(max_age_s=600)
    assert not cache.handle(BASE, topic, b'{"temperature": 1}')
    assert cache.devices() == {}


def test_cache_ignores_payloads_that_are_not_json_objects():
    cache = DeviceCache(max_age_s=600)
    assert not cache.handle(BASE, "zigbee2mqtt/x", b"online")
    assert not cache.handle(BASE, "zigbee2mqtt/x", b"[1, 2]")


def test_friendly_names_may_contain_slashes_and_values_go_stale():
    clock = Clock()
    cache = DeviceCache(max_age_s=600, clock=clock)
    cache.handle(BASE, "zigbee2mqtt/boven/kamer jan", b'{"temperature": 194}')
    assert cache.value(sensor("boven/kamer jan", factor=10)) == pytest.approx(19.4)
    clock.t += 601
    assert cache.value(sensor("boven/kamer jan", factor=10)) is None


def test_number():
    assert number(True) == 1 and number(3) == 3.0 and number("3") is None and number(None) is None


def test_slug():
    assert slug("Kamer Jan (boven)") == "kamer_jan_boven"
    assert slug("Zolder é") == "zolder_e"
    assert slug("!!!") == "sensor"


def test_rooms_yaml_loads_and_reads_back(tmp_path: Path):
    sensors = [
        RoomSensor("0x00158d0001", "Woonkamer", True, True),
        RoomSensor("Badkamer sensor", "Badkamer", False, True),
        RoomSensor("0x00158d0002", "Woonkamer", True, False),  # a second sensor in the same room
    ]
    path = tmp_path / "rooms.yaml"
    path.write_text(rooms_yaml(sensors))
    pump = tmp_path / "pump.yaml"
    pump.write_text("profile: {id: test/pump, name: pump, driver: modbus_tcp}\nregisters: []\n")
    merged = merge_profiles([pump, path])  # a rooms profile always comes with a heat pump profile
    assert [r.id for r in merged.registers] == [
        "room_woonkamer_temp",
        "room_woonkamer_humidity",
        "room_badkamer_humidity",
        "room_woonkamer_0x00158d0002_temp",
    ]
    assert current_sensors(merged) == sensors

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


def test_any_mqtt_message_becomes_fields():
    from heatzie.collector.mqtt import base_topics, parse

    assert parse(b'{"temperature": 20.8, "humidity": 54}') == {"temperature": 20.8, "humidity": 54}
    assert parse(b"20.5") == {"value": 20.5} and parse(b" 20,5 ") == {"value": 20.5}
    assert parse(b'{"AM2301": {"Temperature": 20.5, "Humidity": 48}}') == {
        "AM2301.Temperature": 20.5,
        "AM2301.Humidity": 48,
    }
    assert parse(b"online") is None and parse(b"true") is None and parse(b"\xff") is None
    assert base_topics("zigbee2mqtt, esphome/ ;tele") == ("zigbee2mqtt", "esphome", "tele") and base_topics(" ") == ()


def test_devices_under_several_base_topics_or_none():
    from heatzie.collector.mqtt import DeviceCache
    from heatzie.profiles.model import Register

    cache = DeviceCache(600, clock=lambda: 100.0)
    assert cache.handle(("zigbee2mqtt", "esphome"), "zigbee2mqtt/Woonkamer", b'{"temperature": 21}')
    assert cache.handle(("zigbee2mqtt", "esphome"), "esphome/sensor/hal_temp/state", b"19.5")
    assert not cache.handle(("zigbee2mqtt", "esphome"), "zigbee2mqtt/bridge/info", b'{"version": 2}')
    assert not cache.handle(("zigbee2mqtt",), "other/topic", b"1")
    assert not cache.handle((), "homeassistant/sensor/x/config", b'{"expire_after": 60}')
    assert cache.handle((), "tele/kamer/SENSOR", b'{"AM2301": {"Temperature": 18.2}}')  # no base: every topic
    assert set(cache.devices()) == {"Woonkamer", "sensor/hal_temp/state", "tele/kamer/SENSOR"}
    reg = Register(
        id="x", name="x", device="sensor/hal_temp/state", key="value", unit="°C", group="rooms", role="room_temp"
    )
    assert cache.value(reg) == 19.5


def test_the_temperature_and_humidity_fields_are_guessed():
    from heatzie.profiles.rooms import HUMIDITY, TEMPERATURE, guess_field

    assert guess_field(["battery", "humidity", "temperature"], TEMPERATURE) == "temperature"
    assert guess_field(["AM2301.Humidity", "AM2301.Temperature", "TempUnit"], TEMPERATURE) == "AM2301.Temperature"
    assert guess_field(["AM2301.Humidity", "AM2301.Temperature"], HUMIDITY) == "AM2301.Humidity"
    assert guess_field(["tC", "tF"], TEMPERATURE) == "tC" and guess_field(["rh"], HUMIDITY) == "rh"
    assert guess_field(["value"], TEMPERATURE, "sensor/hal_temp/state") == "value"
    assert guess_field(["value"], HUMIDITY, "sensor/hal_temp/state") is None
    assert guess_field(["battery", "linkquality"], TEMPERATURE) is None
    assert RoomSensor("d", "r", "AM2301.Temperature", "").humidity is None


def test_any_field_can_be_a_room_sensor(tmp_path: Path):
    sensors = [RoomSensor("tele/kamer/SENSOR", "Kamer", "AM2301.Temperature", "AM2301.Humidity")]
    path = tmp_path / "rooms.yaml"
    path.write_text(rooms_yaml(sensors))
    pump = tmp_path / "pump.yaml"
    pump.write_text("profile: {id: test/pump, name: pump, driver: modbus_tcp}\nregisters: []\n")
    merged = merge_profiles([pump, path])
    assert [r.key for r in merged.registers] == ["AM2301.Temperature", "AM2301.Humidity"]
    assert current_sensors(merged) == sensors


def test_cache_logs_new_silent_and_returning_devices(caplog):
    import logging

    from heatzie.collector.mqtt import DeviceCache
    from heatzie.profiles.model import Register

    now = [1000.0]
    cache = DeviceCache(max_age_s=60, clock=lambda: now[0])
    reg = Register(id="t", name="t", device="eetkamer/temp_hum", key="temperature", unit="°C", group="rooms")
    with caplog.at_level(logging.INFO, logger="heatzie.collector.mqtt"):
        cache.handle("zigbee2mqtt", "zigbee2mqtt/eetkamer/temp_hum", b'{"temperature": 20.4, "humidity": 55}')
        cache.handle("zigbee2mqtt", "zigbee2mqtt/eetkamer/temp_hum", b'{"temperature": 20.5}')
        now[0] += 120
        assert cache.value(reg) is None
        assert cache.value(reg) is None  # reported once, not at every poll
        cache.handle("zigbee2mqtt", "zigbee2mqtt/eetkamer/temp_hum", b'{"temperature": 20.6}')
    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        "mqtt: new device 'eetkamer/temp_hum', numeric fields: humidity, temperature",
        "mqtt: no message from 'eetkamer/temp_hum' for 2 min (limit 1 min): its values count as missing",
        "mqtt: 'eetkamer/temp_hum' reports again",
    ]
    assert cache.value(reg) == 20.6

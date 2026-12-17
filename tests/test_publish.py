import json
from pathlib import Path

import pytest

from heatzie.collector.drivers.simulator import SimulatorDriver
from heatzie.collector.mqtt import DeviceCache
from heatzie.collector.publish import MqttPublisher, keys, state_payload
from heatzie.collector.service import Collector, make_publisher
from heatzie.config import ConfigError, Settings
from heatzie.db.store import Store
from heatzie.profiles import Register, load_profiles

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"


def reg(id, role=None, enum=None, **kw) -> Register:
    return Register(id=id, name=id, address=1, function="input", type="s16", role=role, enum=enum, group="g", **kw)


PRIORITY = reg("prio", "priority", {10: "Uit", 30: "Verwarming"})


def test_keys_are_roles_unless_missing_or_shared():
    regs = [reg("bt1", "outdoor_temp"), reg("a", "supply_temp"), reg("b", "supply_temp"), reg("x")]
    assert keys(regs) == {"bt1": "outdoor_temp", "a": "a", "b": "b", "x": "x"}


def test_state_payload_has_values_labels_and_nulls():
    regs = [reg("bt1", "outdoor_temp"), PRIORITY, reg("dm", "degree_minutes"), reg("gone", "compressor_hz")]
    payload = state_payload(regs, {"bt1": 3.2, "prio": 30.0, "dm": None}, ts=100)
    assert payload == {
        "ts": 100,
        "outdoor_temp": 3.2,
        "priority": 30,
        "priority_text": "Verwarming",
        "degree_minutes": None,
    }
    assert state_payload([PRIORITY], {"prio": 99.0}, 1)["priority_text"] == "onbekend (99)"


def test_state_payload_leaves_out_mqtt_room_sensors():
    room = Register(id="kamer", name="kamer", device="Woonkamer", key="temperature", role="room_temp", group="rooms")
    assert state_payload([room, reg("bt1", "outdoor_temp")], {"kamer": 20.5, "bt1": 1.0}, 1) == {
        "ts": 1,
        "outdoor_temp": 1.0,
    }


class FakeClient:
    def __init__(self):
        self.sent = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.sent.append((topic, payload, retain))


def publisher() -> tuple[MqttPublisher, FakeClient]:
    pub = MqttPublisher("broker.invalid", topic="/huis/heatzie/")
    pub._client = FakeClient()
    return pub, pub._client


def test_publisher_keeps_last_values_and_skips_while_offline():
    pub, client = publisher()
    regs = [reg("bt1", "outdoor_temp"), reg("set", "heating_curve")]
    assert not pub.publish(regs, {"bt1": 1.0, "set": 7.0}, 10)  # not connected yet: nothing sent
    pub._connected = True
    assert pub.publish(regs, {"bt1": 2.0}, 40)  # the setting was not read this poll
    topic, payload, retain = client.sent[-1]
    assert (topic, retain) == ("huis/heatzie/state", True)
    assert json.loads(payload) == {"ts": 40, "outdoor_temp": 2.0, "heating_curve": 7.0}


def test_own_topic_is_never_a_room_sensor():
    cache = DeviceCache(600, skip=("heatzie",))
    assert not cache.handle("", "heatzie/state", b'{"outdoor_temp": 3}')
    assert not cache.handle("", "heatzie/status", b"online")
    assert cache.handle("", "heatziekamer/temp", b"20")  # only the topic itself, not a prefix of a word
    assert cache.handle("", "zigbee2mqtt/Woonkamer", b'{"temperature": 20}')


def test_publish_settings(tmp_path):
    base = {"HEATZIE_DATA_DIR": str(tmp_path)}
    s = Settings.from_env(base)
    assert (s.mqtt_publish, s.mqtt_publish_topic) == (False, "heatzie")
    assert make_publisher(Settings.from_env({**base, "MQTT_PUBLISH": "true"})) is None  # no broker
    s = Settings.from_env({**base, "MQTT_HOST": "broker.invalid", "MQTT_PUBLISH": "true", "MQTT_PUBLISH_TOPIC": "x/"})
    pub = make_publisher(s)
    assert pub is not None and pub.state_topic == "x/state"
    with pytest.raises(ConfigError):
        Settings.from_env({**base, "MQTT_PUBLISH_TOPIC": "heatzie/#"})


def test_collector_publishes_every_poll(tmp_path):
    profile = load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILE_DIR, include_user=False)
    settings = Settings.from_env({"HEATZIE_SIMULATE": "true", "HEATZIE_DATA_DIR": str(tmp_path)})

    class Recorder:
        def __init__(self):
            self.polls = []

        def publish(self, registers, values, ts):
            self.polls.append(state_payload(registers, values, ts))
            raise OSError("broker gone")  # must not stop the poll

    rec = Recorder()
    collector = Collector(
        settings,
        profile,
        Store(settings.db_path),
        SimulatorDriver(profile),
        publisher=rec,  # type: ignore[arg-type]
    )
    collector.run_probe()
    assert collector.poll_once(ts=1_765_000_000) > 0
    assert collector.poll_once(ts=1_765_000_030) > 0
    assert len(rec.polls) == 2
    first = rec.polls[0]
    assert first["ts"] == 1_765_000_000
    assert {"outdoor_temp", "degree_minutes", "priority", "priority_text"} <= set(first)

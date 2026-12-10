import threading
import time
from pathlib import Path

import pytest

from heatzie.collector.service import NOT_CONFIGURED, build
from heatzie.config import (
    ConfigError,
    Settings,
    clear_ui_settings,
    load_ui_settings,
    save_ui_settings,
    update_ui_settings,
)
from heatzie.db.store import Store

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"


def env(tmp_path, **extra):
    return {"HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_PROFILE_DIR": str(PROFILE_DIR), **extra}


def test_ui_settings_override_the_environment(tmp_path):
    base = env(tmp_path, NIBE_HOST="10.0.0.1", NIBE_PORT="502", POLL_INTERVAL="30")
    assert Settings.from_env(base).nibe_host == "10.0.0.1"
    save_ui_settings(tmp_path, {"NIBE_HOST": "10.0.0.2", "POLL_INTERVAL": "20", "TZ": "ignored"})
    s = Settings.from_env(base)
    assert (s.nibe_host, s.nibe_port, s.poll_interval) == ("10.0.0.2", 502, 20.0)
    assert s.from_ui == ("NIBE_HOST", "POLL_INTERVAL")
    assert "TZ" not in load_ui_settings(tmp_path)
    clear_ui_settings(tmp_path)
    assert Settings.from_env(base).nibe_host == "10.0.0.1"


def test_broken_settings_file_is_ignored(tmp_path):
    (tmp_path / "settings.json").write_text("{not json", encoding="utf-8")
    assert Settings.from_env(env(tmp_path)).from_ui == ()


def test_configured(tmp_path):
    assert not Settings.from_env(env(tmp_path)).configured
    assert Settings.from_env(env(tmp_path, HEATZIE_SIMULATE="true")).configured
    with pytest.raises(ConfigError):
        Settings.from_env(env(tmp_path)).require_source()


def test_collector_waits_for_settings_then_connects(tmp_path):
    """Started without a source, the collector picks up settings saved by the UI."""
    base = env(tmp_path)
    collector = build(Settings.from_env(base))
    collector._env = base
    store = Store(Settings.from_env(base).db_path)
    thread = threading.Thread(target=collector.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 5
        while store.meta().get("status") != NOT_CONFIGURED and time.time() < deadline:
            time.sleep(0.05)
        assert store.meta().get("status") == NOT_CONFIGURED

        save_ui_settings(tmp_path, {"HEATZIE_SIMULATE": "true"})
        store.set_meta(settings_saved_at=time.time())
        deadline = time.time() + 10
        while store.meta().get("status") != "ok" and time.time() < deadline:
            time.sleep(0.05)
        meta = store.meta()
        assert meta.get("status") == "ok"
        assert meta.get("source") == "simulator"
        assert meta.get("probe_found", 0) > 0
    finally:
        collector.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_bad_profile_in_new_settings_keeps_running(tmp_path):
    base = env(tmp_path, HEATZIE_SIMULATE="true")
    collector = build(Settings.from_env(base))
    collector._env = base
    save_ui_settings(tmp_path, {"HEATZIE_PROFILES": "nibe/does_not_exist"})
    collector.apply_settings()
    assert collector.store.meta().get("settings_error")
    assert collector.driver is not None and collector.settings.profiles != ["nibe/does_not_exist"]


def test_version_from_build(monkeypatch):
    from heatzie import version

    monkeypatch.setenv("HEATZIE_VERSION", "1.2.3")
    monkeypatch.setenv("HEATZIE_REVISION", "abcdef0123")
    assert version() == "1.2.3"
    monkeypatch.setenv("HEATZIE_VERSION", "edge")
    assert version() == "edge (abcdef0)"
    monkeypatch.setenv("HEATZIE_VERSION", "dev")
    assert version()[0].isdigit()  # falls back to the installed package version


def test_rejected_settings_are_logged_with_traceback(tmp_path, caplog):
    base = env(tmp_path, HEATZIE_SIMULATE="true")
    collector = build(Settings.from_env(base))
    collector._env = base
    save_ui_settings(tmp_path, {"HEATZIE_PROFILES": "nibe/does_not_exist"})
    collector.apply_settings()
    (record,) = [r for r in caplog.records if r.message.startswith("new settings not applied")]
    assert record.levelname == "ERROR"
    assert record.exc_info is not None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, None), ("", None), ("0", None), ("502", 502), ("502.9", 502), ("1e3", 1000)],
)
def test_optional_port(tmp_path, raw, expected):
    values = {"HEATZIE_DATA_DIR": str(tmp_path)} | ({"NIBE_PORT": raw} if raw is not None else {})
    assert Settings.from_env(values).nibe_port == expected


def test_optional_port_must_be_a_number(tmp_path):
    with pytest.raises(ConfigError, match="NIBE_PORT"):
        Settings.from_env({"HEATZIE_DATA_DIR": str(tmp_path), "NIBE_PORT": "abc"})


def test_settings_forms_keep_each_others_values(tmp_path):
    from heatzie.config import load_ui_settings, update_ui_settings

    update_ui_settings(tmp_path, {"NIBE_HOST": "pump.local"})
    update_ui_settings(tmp_path, {"MQTT_HOST": "broker.local", "MQTT_BASE_TOPIC": "z2m"})
    assert load_ui_settings(tmp_path) == {
        "NIBE_HOST": "pump.local",
        "MQTT_HOST": "broker.local",
        "MQTT_BASE_TOPIC": "z2m",
    }
    s = Settings.from_env({"HEATZIE_DATA_DIR": str(tmp_path)})
    assert (s.nibe_host, s.mqtt_host, s.mqtt_base_topic, s.mqtt_port) == ("pump.local", "broker.local", "z2m", 1883)


def test_mqtt_base_topic_defaults_to_zigbee2mqtt_and_may_be_empty(tmp_path):
    base = {"HEATZIE_DATA_DIR": str(tmp_path), "HEATZIE_SIMULATE": "true"}
    assert Settings.from_env(base).mqtt_base_topic == "zigbee2mqtt"  # unset
    assert Settings.from_env({**base, "MQTT_BASE_TOPIC": " "}).mqtt_base_topic == ""  # every topic
    update_ui_settings(tmp_path, {"MQTT_BASE_TOPIC": "zigbee2mqtt, esphome"})
    assert Settings.from_env(base).mqtt_base_topic == "zigbee2mqtt, esphome"

from pathlib import Path

from heatzie.plan import Marker, Plan
from heatzie.profiles import load_profiles
from heatzie.ui import common as c
from heatzie.ui.plan import marker_view, marker_views, plan_html, targets

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
NOW = 1_000_000


def data(values: dict[str, float]) -> c.Data:
    profile = load_profiles(["nibe/smo_s40", "zigbee2mqtt/example_rooms"], PROFILE_DIR, include_user=False)
    return c.Data(None, profile, {}, {rid: (NOW - 60, v) for rid, v in values.items()})


def first(d: c.Data, role: str) -> str:
    return d.profile.by_role(role)[0].id


def test_targets_offer_mqtt_devices_and_pump_registers():
    d = data({})
    t = targets(d)
    assert t["mqtt:Woonkamer"] == "Woonkamer · Zigbee2MQTT"
    outdoor = first(d, "outdoor_temp")
    assert f"reg:{outdoor}" in t and "BT1" in t[f"reg:{outdoor}"]
    assert next(iter(t)).startswith("mqtt:")  # room sensors first


def test_a_mqtt_marker_shows_temperature_and_humidity():
    d = data({"room_woonkamer_temp": 21.04, "room_woonkamer_humidity": 47.6})
    v = marker_view(d, Marker("mqtt:Woonkamer", 30, 40), max_age_s=600, now=NOW)
    assert (v.label, v.values, v.stale) == ("Woonkamer", ("21,0 °C", "48 % RV"), False)
    assert v.fill != "#ffffff"  # coloured by temperature


def test_a_pump_register_marker_and_stale_or_missing_sensors():
    d = data({})
    outdoor = first(d, "outdoor_temp")
    d.latest_values[outdoor] = (NOW - 60, 3.2)
    v = marker_view(d, Marker(f"reg:{outdoor}", 5, 5, "Buiten"), max_age_s=600, now=NOW)
    assert (v.label, v.values) == ("Buiten", ("3,2 °C",))
    old = marker_view(d, Marker(f"reg:{outdoor}", 5, 5), max_age_s=30, now=NOW)
    assert old.stale and old.values == ("–",) and "BT1" in old.label
    assert marker_view(d, Marker("reg:gone", 1, 1), 600, NOW) is None
    assert marker_view(d, Marker("mqtt:gone", 1, 1), 600, NOW) is None


def test_html_places_labels_and_escapes_text():
    d = data({"room_badkamer_temp": 22.0})
    plan = Plan("plan.png", (Marker("mqtt:Badkamer", 12.5, 80, "<b>Bad</b>"), Marker("reg:gone", 1, 1)))
    views = marker_views(d, plan, 10**9)
    assert len(views) == 1
    html = plan_html("data:image/png;base64,AAAA", views, grid=True)
    assert "left:12.5%;top:80%" in html and "&lt;b&gt;Bad&lt;/b&gt;" in html and "<b>" not in html
    assert html.count("dashed") == 18  # grid lines every 10 %
    assert "dashed" not in plan_html("data:image/png;base64,AAAA", views)

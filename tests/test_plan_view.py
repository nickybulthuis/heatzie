import base64
import xml.etree.ElementTree as ET
from pathlib import Path

from heatzie.plan import Marker, Plan
from heatzie.profiles import load_profiles
from heatzie.ui import common as c
from heatzie.ui import iso_house
from heatzie.ui.plan import (
    ACCENT,
    default_flows,
    effective,
    flow_views,
    flows_svg,
    house_html,
    marker_view,
    marker_views,
    plan_html,
    pump_state,
    targets,
)
from heatzie.ui.schematic import PRIO_HW

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
NOW = 1_000_000


def data(values: dict[str, float]) -> c.Data:
    profile = load_profiles(
        ["nibe/smo_s40", "nibe/s2060_6", "zigbee2mqtt/example_rooms"], PROFILE_DIR, include_user=False
    )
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
    assert v.accent != ACCENT and v.note == ""  # glows by temperature; humidity is fine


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
    d = data({"room_badkamer_temp": 22.0, "room_badkamer_humidity": 80.0})
    plan = Plan("plan.png", (Marker("mqtt:Badkamer", 12.5, 80, "<b>Bad</b>"), Marker("reg:gone", 1, 1)))
    views = marker_views(d, plan, 10**10)
    assert len(views) == 1 and views[0].note == "vochtig"
    html = plan_html("data:image/png;base64,AAAA", (300, 200), views, grid=True)
    assert "left:12.5%;top:80%" in html and "&lt;b&gt;Bad&lt;/b&gt;" in html and "<b>" not in html
    assert html.count("dashed") == 18  # grid lines every 10 %
    assert "dashed" not in plan_html("data:image/png;base64,AAAA", (300, 200), views)


def test_built_in_house_places_pump_and_room_sensors_by_default():
    d = data({})
    shown = effective(Plan(), d)
    targets_ = [m.target for m in shown.markers]
    assert f"reg:{first(d, 'outdoor_temp')}" in targets_
    assert targets_[-3:] == ["mqtt:Woonkamer", "mqtt:Slaapkamer", "mqtt:Badkamer"]
    assert {f.kind for f in shown.flows} == {"supply", "return", "hot_water"}
    for m in shown.markers:
        assert 0 <= m.x <= 100 and 0 <= m.y <= 100
    for f in shown.flows:
        assert all(0 <= x <= 100 and 0 <= y <= 100 for x, y in f.points)
    # Once you place sensors yourself, or use your own picture, nothing is added.
    own = Plan(None, (Marker("mqtt:Woonkamer", 50, 50),))
    assert effective(own, d) == own
    assert effective(Plan("plan.png"), d) == Plan("plan.png")


def test_pipes_light_up_for_what_the_pump_does():
    heat = data({})
    heat.latest_values[first(heat, "compressor_hz")] = (NOW, 42.0)
    text, _, heating, hot_water = pump_state(heat)
    assert (text, heating, hot_water) == ("Verwarmen · 42 Hz", True, False)
    flows = flow_views(Plan(None, (), default_flows()), heating, hot_water)
    assert {f.kind: f.active for f in flows} == {"supply": True, "return": True, "hot_water": False}
    heat.latest_values[first(heat, "priority")] = (NOW, PRIO_HW)
    assert pump_state(heat)[0].startswith("Warm water")
    assert pump_state(data({}))[0] == "Compressor uit"
    svg = base64.b64decode(flows_svg(flows, (1200, 780)).split(",", 1)[1]).decode()
    ET.fromstring(svg)
    assert svg.count('class="run"') == 4  # glow and core on the two active pipes, none on hot water


def test_house_html_with_the_built_in_house(tmp_path):
    html = house_html(Plan(), data({"room_woonkamer_temp": 20.5}), tmp_path, 10**10)
    assert "data:image/svg+xml;base64," in html and "20,5 °C" in html
    assert house_html(Plan("plan.png"), data({}), tmp_path, 60) is None  # own picture whose file is gone


def test_iso_house_is_valid_svg():
    ET.fromstring(iso_house.house_svg(False))
    assert 'class="still"' in iso_house.house_svg(False) and 'class="still"' not in iso_house.house_svg(True)

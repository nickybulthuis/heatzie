import base64
import xml.etree.ElementTree as ET
from pathlib import Path

from heatzie.plan import Flow, Marker, Plan
from heatzie.profiles import load_profiles
from heatzie.profiles.house import Floor, House, Room
from heatzie.ui import common as c
from heatzie.ui import iso_house
from heatzie.ui.plan import (
    ACCENT,
    comfort_color,
    drawn,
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


HOUSE = House(
    (Floor("Begane grond", 0), Floor("Eerste verdieping", 1), Floor("Zolder", 2), Floor("Kelder", -1)),
    (
        Room("Woonkamer", "Begane grond", "Woonkamer", kind="woonkamer", width=2),
        Room("Keuken", "Begane grond"),
        Room("Slaapkamer", "Eerste verdieping", "Slaapkamer", kind="slaapkamer"),
        Room("Badkamer", "Eerste verdieping", "Badkamer", kind="badkamer"),
        Room("Werkkamer", "Zolder"),
        Room("Garage", "Kelder", kind="garage"),
    ),
)


def test_drawn_house_has_a_label_per_room_and_pump_value():
    d = data({"room_woonkamer_temp": 21.0, "room_woonkamer_humidity": 70.0, "room_slaapkamer_temp": 14.0})
    drawing, markers = drawn(HOUSE, d, 10**10, running=False)
    ET.fromstring(drawing.svg)
    by_label = {m.label: m for m in markers}
    assert {"Woonkamer", "Keuken", "Slaapkamer", "Badkamer", "Werkkamer", "Garage", "Buiten"} <= set(by_label)
    assert by_label["Woonkamer"].values == ("21,0 °C", "70 % RV") and by_label["Woonkamer"].note == "vochtig"
    assert by_label["Woonkamer"].accent == comfort_color(21.0, (19.5, 22.0)) == "#69db7c"
    assert by_label["Slaapkamer"].accent == comfort_color(14.0, (15.5, 19.0)) == "#74c0fc"
    assert by_label["Keuken"].values == () and not by_label["Keuken"].stale  # a room without a sensor
    assert by_label["Badkamer"].stale  # a sensor without recent values
    for m in markers:
        assert 0 <= m.x <= 100 and 0 <= m.y <= 100, m
    # Floors are stacked by level: the attic is drawn above the ground floor, the basement below it.
    assert by_label["Werkkamer"].y < by_label["Slaapkamer"].y < by_label["Woonkamer"].y < by_label["Garage"].y
    # Within a floor, rooms go from left to right, a wider room taking more room.
    assert by_label["Woonkamer"].x < by_label["Keuken"].x
    for kind, points in drawing.flows:
        assert kind in ("supply", "return", "hot_water")
        assert all(0 <= x <= 100 and 0 <= y <= 100 for x, y in points)


def test_drawing_grows_with_floors_and_stays_valid_when_empty():
    one = iso_house.draw([iso_house.FloorBox("Begane grond", 0, (iso_house.RoomBox("A"),))])
    three = iso_house.draw([iso_house.FloorBox(str(i), i, (iso_house.RoomBox("A"),)) for i in range(3)])
    assert three.size[1] > one.size[1] and three.size[0] == one.size[0]
    ET.fromstring(iso_house.draw([]).svg)
    assert 'class="still"' in one.svg and 'class="still"' not in iso_house.draw([], running=True).svg


def test_a_comfort_colour_per_kind_of_room():
    assert comfort_color(None, (19, 22)) != comfort_color(20, (19, 22))
    assert comfort_color(8, None) == "#b197fc"  # garage, attic: not judged
    assert comfort_color(25, (19, 22)) == "#ff6b6b" and comfort_color(16, (19, 22)) == "#4dabf7"


def test_pipes_light_up_for_what_the_pump_does():
    heat = data({})
    heat.latest_values[first(heat, "compressor_hz")] = (NOW, 42.0)
    text, _, heating, hot_water = pump_state(heat)
    assert (text, heating, hot_water) == ("Verwarmen · 42 Hz", True, False)
    pipes = (Flow("supply", ((1, 1), (2, 2))), Flow("return", ((2, 2), (1, 1))), Flow("hot_water", ((3, 3), (4, 4))))
    flows = flow_views(Plan(None, (), pipes), heating, hot_water)
    assert {f.kind: f.active for f in flows} == {"supply": True, "return": True, "hot_water": False}
    heat.latest_values[first(heat, "priority")] = (NOW, PRIO_HW)
    assert pump_state(heat)[0].startswith("Warm water")
    assert pump_state(data({}))[0] == "Compressor uit"
    svg = base64.b64decode(flows_svg(flows, (1200, 780)).split(",", 1)[1]).decode()
    ET.fromstring(svg)
    assert svg.count('class="run"') == 4  # glow and core on the two active pipes, none on hot water


def test_house_html_draws_the_house_or_your_own_picture(tmp_path):
    html = house_html(Plan(), data({"room_woonkamer_temp": 20.5}), tmp_path, 10**10, house=HOUSE)
    assert "data:image/svg+xml;base64," in html and "20,5 °C" in html and "Keuken" in html
    assert house_html(Plan("plan.png"), data({}), tmp_path, 60) is None  # own picture whose file is gone


def test_every_heated_room_has_its_own_branch_from_the_floor_mains():
    rooms = (iso_house.RoomBox("A"), iso_house.RoomBox("B", 2), iso_house.RoomBox("Garage", heated=False))
    one = iso_house.draw([iso_house.FloorBox("Begane grond", 0, rooms)])
    two = iso_house.draw([iso_house.FloorBox("Begane grond", 0, rooms), iso_house.FloorBox("Boven", 1, rooms[:1])])
    # Unit to riser, the supply main along the floor, and a branch per heated room (not the garage).
    assert [k for k, _ in one.flows].count("supply") == 1 + 1 + 2
    # A second floor adds the riser (2), its mains (2) and one room branch (2).
    assert len(two.flows) - len(one.flows) == 6
    # Each branch rises into its own room: they start at different places along the main.
    starts = [pts[0][0] for k, pts in one.flows if k == "supply"][-2:]
    assert starts[0] != starts[1]


def test_room_labels_are_compact_and_stay_within_their_room():
    d = data({"room_woonkamer_temp": 21.0, "room_woonkamer_humidity": 47.0})
    _, markers = drawn(HOUSE, d, 10**10, running=False)
    room = next(m for m in markers if m.label == "Woonkamer")
    pump = next(m for m in markers if m.label == "Buiten")
    assert room.max_width is not None and 0 < room.max_width < 40 and pump.max_width is None
    html = plan_html("data:image/png;base64,AAAA", (1200, 700), [room])
    assert f"max-width:{room.max_width * 0.92:.2f}%" in html and "47%" in html and "text-overflow:ellipsis" in html

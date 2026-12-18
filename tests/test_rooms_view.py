from pathlib import Path

import pandas as pd
import pytest

from heatzie.layout import GROUND, Layout, Place, floor_means
from heatzie.profiles import load_profiles
from heatzie.ui import common as c
from heatzie.ui.views.rooms import (
    PumpNow,
    RoomNow,
    band,
    card,
    floor_series,
    house_grid,
    house_svg,
    humidity_note,
    rooms_now,
    temp_color,
)

FRONT, BACK = "Voorzijde", "Achterzijde"
PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
NOW = 1_000_000


class _Store:
    def series(self, ids, since, until=None, step=None):
        return []


def data(values: dict[str, tuple[int, float]]) -> c.Data:
    profile = load_profiles(["nibe/smo_s40", "zigbee2mqtt/example_rooms"], PROFILE_DIR)
    d = c.Data(_Store(), profile, {}, {})
    for name, regs in d.rooms().items():
        for kind, reg in regs.items():
            if f"{name}_{kind}" in values:
                d.latest_values[reg.id] = values[f"{name}_{kind}"]
    return d


LAYOUT = Layout(
    {
        "Woonkamer": Place(GROUND, BACK),
        "Keuken": Place(GROUND, FRONT),
        "Slaapkamer": Place("Eerste verdieping", FRONT),
        "Badkamer": Place("Eerste verdieping", BACK),
    },
    ("Keuken",),
)


def test_rooms_now_with_fresh_stale_missing_and_extra_rooms():
    d = data({"Woonkamer_temp": (NOW - 10, 21.0), "Woonkamer_humidity": (NOW - 10, 70.0), "Slaapkamer_temp": (0, 14.0)})
    by_name = {r.name: r for r in rooms_now(d, 600, NOW, LAYOUT)}
    living = by_name["Woonkamer"]
    assert (living.temp, living.humidity, living.note, living.stale) == (21.0, 70.0, "vochtig", False)
    assert by_name["Slaapkamer"].temp is None and by_name["Slaapkamer"].stale  # too old
    assert not by_name["Keuken"].sensor and not by_name["Keuken"].stale  # a room without a sensor
    html = card(living)
    assert "Woonkamer" in html and "21,0" in html and "70 %" in html and "vochtig" in html
    assert "geen sensor" in card(by_name["Keuken"])


def test_drawing_stacks_floors_under_the_roof_with_sides_and_means():
    rooms = [RoomNow("Slaapkamer", 17.0, has_temp=True, trend=-0.4), RoomNow("Woonkamer", 21.0, has_temp=True)]
    svg, width = house_svg(rooms, LAYOUT, PumpNow(outdoor=3.5, supply=35.0, ret=30.0, heating=True))
    assert width > 0 and svg.startswith("<svg")
    assert svg.index("HELE HUIS") < svg.index("Eerste verdieping") < svg.index("Begane grond")  # roof, then floors
    assert "VOORZIJDE" in svg and "ACHTERZIJDE" in svg
    assert "19,0 °C" in svg  # the whole house
    assert "°C</tspan><tspan" in svg and "▼ 0,4</tspan></text>" in svg  # the trend right after the temperature
    assert "gem. 17,0 °C" in svg and "gem. 21,0 °C" in svg  # per floor and per side
    assert "BUITEN" in svg and "3,5 °C" in svg and "aanvoer 35,0 °C" in svg and "retour 30,0 °C" in svg
    assert 'class="flow"' in svg and "verwarmt het huis" in svg
    idle, _ = house_svg(rooms, LAYOUT, PumpNow(heating=False))
    assert 'class="flow"' not in idle and "verwarmt nu niet" in idle and "BUITEN" not in idle
    plain = house_grid(rooms, Layout())  # nothing placed: one row of cards, no drawing
    assert "<img" not in plain and "Woonkamer" in plain


def test_floor_means():
    temps = {"Woonkamer": 21.0, "Keuken": 22.0, "Slaapkamer": 18.0, "Badkamer": 20.0}
    assert floor_means(temps, LAYOUT) == {"Eerste verdieping": 19.0, GROUND: 21.5}


def test_floor_series_averages_rooms_per_floor():
    idx = pd.date_range("2026-12-10 10:00", periods=2, freq="15min", tz="UTC")
    df = pd.DataFrame({"Woonkamer": [20.0, 21.0], "Keuken": [22.0, 23.0], "Slaapkamer": [18.0, 18.0]}, index=idx)
    floors = floor_series(df, LAYOUT)
    assert list(floors.columns) == ["Eerste verdieping", GROUND]
    assert list(floors[GROUND]) == [21.0, 22.0]


def test_colours_and_notes():
    assert temp_color(None) != temp_color(20.0) != temp_color(16.0) != temp_color(26.0)
    assert humidity_note(70) == "vochtig" and humidity_note(30) == "droog" and humidity_note(50) == ""


def test_bedrooms_are_coloured_cooler_and_bathrooms_warmer():
    living, bedroom, bathroom = band(17.5), band(17.5, "slaap"), band(17.5, "bad")
    assert living == band(18.0, "woon") == band(18.0, "onbekend")  # no or an unknown kind is living space
    assert bedroom == band(20.0) and bedroom != living  # 17.5 °C is fine in a bedroom, cool in the living room
    assert bathroom == band(16.0) and bathroom != living  # and cold in a bathroom
    assert band(19.0) == band(16.0, "slaap") == band(20.0, "bad")  # a limit belongs to the band above it


def test_legend_shows_the_kinds_in_use():
    layout = Layout({"A": Place(GROUND, kind="slaap"), "B": Place(GROUND)}, floors=(GROUND,))
    rooms = [RoomNow("A", 17.5, has_temp=True), RoomNow("B", 20.0, has_temp=True)]
    out = house_grid(rooms, layout)
    assert "Woonruimte" in out and "Slaapkamer" in out and "Badkamer" not in out
    assert "&lt; 14,0" in out and "16,0–19,0" in out and "≥ 24,0" in out
    assert "Woonruimte" not in house_grid([RoomNow("C", sensor=False)], Layout(extra=("C",)))  # nothing to explain


def test_layout_round_trips_and_ignores_unknown_values(tmp_path):
    from heatzie.layout import load_layout, save_layout

    save_layout(tmp_path, LAYOUT)
    assert load_layout(tmp_path) == LAYOUT
    odd = Layout.from_json({"rooms": {"A": {"floor": " ", "side": "links"}, "B": 3}, "extra": ["A", " "]})
    assert odd.place("A") == Place() and "B" not in odd.places and odd.extra == ("A",)
    assert load_layout(tmp_path / "none") is None


def test_edited_tables_become_a_layout():
    from heatzie.ui.views.settings import edited_layout

    sensors = pd.DataFrame(
        [
            {
                "Apparaat": "s1",
                "Naam": "Woonkamer",
                "Verdieping": GROUND,
                "Groep": BACK,
                "Verwarming": "Vloerverwarming",
                "Soort": "Woonruimte",
                "Bijhouden": True,
                "Temperatuur": "temperature",
                "Luchtvochtigheid": "humidity",
            },
            {
                "Apparaat": "s2",
                "Naam": "Kast",
                "Verdieping": GROUND,
                "Groep": None,
                "Bijhouden": False,
                "Temperatuur": "temperature",
                "Luchtvochtigheid": None,
            },
        ]
    )
    extra = pd.DataFrame(
        [
            {"Kamer": "Hal", "Verdieping": GROUND, "Groep": FRONT, "Verwarming": "Radiator", "Soort": "Slaapkamer"},
            {"Kamer": None},
        ]
    )
    layout = edited_layout(sensors, extra)
    assert layout.place("Woonkamer") == Place(GROUND, BACK, "vloer", "woon")
    assert "Kast" not in layout.places  # not ticked
    assert layout.extra == ("Hal",) and layout.place("Hal") == Place(GROUND, FRONT, "radiator", "slaap")


def test_heating_type_is_stored_and_drawn():
    from heatzie.layout import heating_key

    layout = Layout(
        {
            "A": Place(GROUND, FRONT, "vloer"),
            "B": Place(GROUND, BACK, "radiator"),
            "C": Place(GROUND, BACK, "convector", "bad"),
        },
        floors=(GROUND,),
    )
    assert Layout.from_json(layout.to_json()) == layout
    assert heating_key("Convector met ventilator") == "convector" and heating_key("kachel") is None
    assert heating_key("Convector zonder ventilator") == "convector_zonder"
    rooms = [RoomNow(n, 20.0, has_temp=True) for n in "ABC"]
    heating, _ = house_svg(rooms, layout, PumpNow(heating=True))
    assert heating.count('class="fan"') == 2  # the convector's two fans turn
    idle, _ = house_svg(rooms, layout, PumpNow(heating=False))
    assert 'class="fan"' not in idle and idle.count("<circle") >= 2  # still drawn, standing still


def test_sensors_get_unique_default_names():
    from heatzie.ui.views.settings import unique_names

    devices = ["shelly1/status", "shelly2/status", "zolder/temp", "kelder/Zolder", "hal"]
    names = unique_names(devices, {"hal": "Woonkamer"})
    assert names == {
        "shelly1/status": "shelly1/status",  # same last part: the whole topic
        "shelly2/status": "shelly2/status",
        "zolder/temp": "temp",
        "kelder/Zolder": "Zolder",
        "hal": "Woonkamer",  # saved name kept
    }
    assert unique_names(["a/Woonkamer"], {"x": "Woonkamer"}) == {"a/Woonkamer": "Woonkamer"}  # x not shown
    assert unique_names(["a/b", "b"], {"b": "B"}) == {"a/b": "a/b", "b": "B"}  # case-insensitive


def test_duplicate_names_of_ticked_sensors_are_found():
    from heatzie.ui.views.settings import duplicate_names

    def row(device, name, ticked=True):
        return {"Apparaat": device, "Naam": name, "Bijhouden": ticked, "Temperatuur": "t", "Luchtvochtigheid": None}

    edited = pd.DataFrame([row("a", "Kamer"), row("b", "kamer "), row("c", "Hal"), row("d", "Hal", ticked=False)])
    assert duplicate_names(edited) == ["Kamer"]


def test_floors_and_groups_are_free_to_choose():
    layout = Layout(
        {"A": Place("Boven", "Noord"), "B": Place("Boven", "Zuid"), "C": Place("Onder", "Oost"), "D": Place("Kelder")},
        floors=("Boven", "Onder"),
        groups=("Noord", "Zuid", "Oost"),
    )
    assert layout.floor_order() == ["Boven", "Onder", "Kelder"]  # a floor no longer listed still shows, last
    rooms = [RoomNow(n, t, has_temp=True) for n, t in (("A", 18.0), ("B", 20.0), ("C", 22.0), ("D", 12.0))]
    html, _ = house_svg(rooms, layout)
    assert html.index("NOORD") < html.index("ZUID") < html.index("OOST")
    assert html.index("Boven") < html.index("Onder") < html.index("Kelder")


def test_rooms_without_a_floor_come_after_the_picture():
    layout = Layout({"Zolderkamer": Place("Boven", "Noord")}, floors=("Boven",), groups=("Noord",))
    rooms = [RoomNow("Zolderkamer", 18.0, has_temp=True), RoomNow("Hal", 19.0, has_temp=True)]
    out = house_grid(rooms, layout)
    assert out.index("<img") < out.index("Niet ingedeeld") < out.index("Hal")
    svg, _ = house_svg(rooms, layout)
    assert "Zolderkamer" in svg and "Hal" not in svg


def test_old_layout_files_still_read():
    old = Layout.from_json({"rooms": {"A": {"floor": "Begane grond", "side": "voor"}}})
    assert old.place("A") == Place("Begane grond", "Voorzijde") and old.groups == ("Voorzijde", "Achterzijde")


def test_room_sensors_added_after_the_last_probe_are_shown():
    """Without a heat pump no new probe runs; renamed or new room sensors must still show up."""
    from heatzie.db.store import ProbeRow

    profile = load_profiles(["nibe/smo_s40", "zigbee2mqtt/example_rooms"], PROFILE_DIR)
    pump = next(r for r in profile.registers if not r.is_mqtt)
    room = next(r for r in profile.mqtt_registers if r.role == "room_temp")

    def row(reg, status):
        return ProbeRow(reg.id, reg.name, reg.role, "input", 0, "s16", "", status, None, None, None, NOW)

    old_probe = {pump.id: row(pump, "found")}  # an earlier probe, before any room sensor existed
    d = c.Data(_Store(), profile, old_probe, {})
    assert room.room in d.rooms() and room in d.regs_usable()
    assert d.reg("room_temp") is not None
    rejected = c.Data(_Store(), profile, {**old_probe, room.id: row(room, "not_found")}, {})
    assert room not in rejected.regs_usable()
    other_pump = next(r for r in profile.registers if not r.is_mqtt and r.id != pump.id)
    assert other_pump not in d.regs_usable()  # Modbus registers still follow the probe


def test_chart_step_keeps_long_periods_to_about_2000_points():
    from heatzie.ui.views.rooms import chart_step

    assert chart_step(NOW - 3600, now=NOW) == 60  # at least a minute
    assert chart_step(NOW - 30 * 86400, now=NOW) == 30 * 86400 // 2000


def test_span_range_widens_a_flat_series_around_its_middle():
    df = pd.DataFrame({"Woonkamer": [20.3, 20.7, 21.1], "Slaapkamer": [None, 20.5, None]})
    assert c.span_range(df, 8.0) == pytest.approx([16.7, 24.7])


def test_span_range_keeps_autorange_when_data_is_wide_enough_or_empty():
    assert c.span_range(pd.Series([12.0, 21.0]), 8.0) is None
    assert c.span_range(pd.Series([12.0, 20.0]), 8.0) is None
    assert c.span_range(pd.DataFrame({"a": [None, None]}), 8.0) is None
    assert c.span_range(pd.DataFrame(), 8.0) is None

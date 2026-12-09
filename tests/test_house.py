import xml.etree.ElementTree as ET

from heatzie.ui.house import (
    COLD,
    COOL,
    GOOD,
    HOT,
    NEUTRAL,
    NONE,
    WARM,
    FloorView,
    RoomView,
    house_svg,
    humidity_note,
    temp_fill,
)
from heatzie.ui.schematic import PRIO_HW


class Fake:
    def __init__(self, values):
        self.values = values

    def has(self, *roles):
        return all(r in self.values for r in roles)

    def value(self, role):
        return self.values.get(role)

    def text(self, role, unit=True):
        v = self.values.get(role)
        return "–" if v is None else f"{v}"

    def code(self, role):
        return None


def rooms(n: int) -> list[FloorView]:
    views = tuple(RoomView(f"Kamer {i}", 20.0 + i, f"{20 + i},0 °C", 50.0, "50 %", i == 0) for i in range(n))
    return [FloorView("Begane grond", 0, views)]


def height(svg: str) -> float:
    return float(ET.fromstring(svg).get("viewBox").split()[3])


def test_house_shows_rooms_values_and_flow_while_heating():
    svg = house_svg(rooms(2), Fake({"compressor_hz": 40, "supply_temp": 35.2, "outdoor_temp": 3.1}))
    ET.fromstring(svg)
    assert "Kamer 1" in svg and "21,0 °C" in svg and "50 % RV" in svg and "hoofdkamer" in svg
    assert "Begane grond" in svg
    assert "aanvoer 35.2" in svg and 'class="flow"' in svg and 'class="fan"' in svg


def test_no_flow_into_the_house_while_making_hot_water_or_off():
    hot_water = house_svg(rooms(1), Fake({"compressor_hz": 60, "priority": PRIO_HW}))
    assert 'class="flow"' not in hot_water and "warm water" in hot_water
    off = house_svg(rooms(1), Fake({}))
    assert 'class="flow"' not in off and "compressor uit" in off


def test_house_grows_with_rooms_and_floors():
    assert height(house_svg(rooms(7), Fake({}))) > height(house_svg(rooms(3), Fake({})))
    two = [FloorView("Zolder", 2, ()), *rooms(3)]
    assert height(house_svg(two, Fake({}))) > height(house_svg(rooms(3), Fake({})))
    ET.fromstring(house_svg([], Fake({})))


def test_floors_are_drawn_top_down_with_the_basement_below_ground():
    floors = [
        FloorView("Kelder", -1, (RoomView("Wijnkelder", None, "", None, "", comfort=None),)),
        *rooms(1),
        FloorView("Eerste verdieping", 1, (RoomView("Slaapkamer", 17.0, "17,0 °C", None, "", comfort=(15.5, 19)),)),
    ]
    svg = house_svg(floors, Fake({}))
    ET.fromstring(svg)
    assert svg.index("Eerste verdieping") < svg.index("Begane grond") < svg.index("Kelder")
    assert "geen sensor" in svg and "#f4efe8" in svg  # a room without a sensor; earth around the basement


def test_tile_colour_follows_the_kind_of_room():
    bedroom, living = (15.5, 19.0), (19.5, 22.0)
    assert temp_fill(17, bedroom) == GOOD and temp_fill(17, living) == COLD
    assert temp_fill(19, living) == COOL and temp_fill(23, living) == WARM and temp_fill(25, living) == HOT
    assert temp_fill(8, None) == NEUTRAL and temp_fill(None, living) == NONE


def test_missing_values_and_humidity_notes():
    svg = house_svg([FloorView("", 0, (RoomView("Zolder", None, "–", None, "", False),))], Fake({}))
    assert "Zolder" in svg and " RV" not in svg
    assert (humidity_note(70), humidity_note(30), humidity_note(50), humidity_note(None)) == (
        "vochtig",
        "droog",
        "",
        "",
    )

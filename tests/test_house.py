import xml.etree.ElementTree as ET

from heatzie.ui.house import RoomView, house_svg, humidity_note, temp_fill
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


def rooms(n: int) -> list[RoomView]:
    return [RoomView(f"Kamer {i}", 20.0 + i, f"{20 + i},0 °C", 50.0, "50 %", i == 0) for i in range(n)]


def test_house_shows_rooms_values_and_flow_while_heating():
    svg = house_svg(rooms(2), Fake({"compressor_hz": 40, "supply_temp": 35.2, "outdoor_temp": 3.1}))
    ET.fromstring(svg)
    assert "Kamer 1" in svg and "21,0 °C" in svg and "50 % RV" in svg and "hoofdkamer" in svg
    assert "aanvoer 35.2" in svg and 'class="flow"' in svg and 'class="fan"' in svg


def test_no_flow_into_the_house_while_making_hot_water_or_off():
    hot_water = house_svg(rooms(1), Fake({"compressor_hz": 60, "priority": PRIO_HW}))
    assert 'class="flow"' not in hot_water and "warm water" in hot_water
    off = house_svg(rooms(1), Fake({}))
    assert 'class="flow"' not in off and "compressor uit" in off


def test_house_grows_with_the_number_of_rooms():
    def height(svg: str) -> float:
        return float(ET.fromstring(svg).get("viewBox").split()[3])

    assert height(house_svg(rooms(7), Fake({}))) > height(house_svg(rooms(3), Fake({})))
    ET.fromstring(house_svg([], Fake({})))


def test_missing_values_and_humidity_notes():
    svg = house_svg([RoomView("Zolder", None, "–", None, "", False)], Fake({}))
    assert "Zolder" in svg and " RV" not in svg
    assert temp_fill(None) != temp_fill(20.5) != temp_fill(25)
    assert (humidity_note(70), humidity_note(30), humidity_note(50), humidity_note(None)) == (
        "vochtig",
        "droog",
        "",
        "",
    )

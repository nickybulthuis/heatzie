import xml.etree.ElementTree as ET

from heatzie.ui.schematic import PRIO_HW, schematic_svg


class Fake:
    def __init__(self, values, codes=None):
        self.values, self.codes = values, codes or {}

    def has(self, *roles):
        return all(r in self.values for r in roles)

    def value(self, role):
        return self.values.get(role)

    def text(self, role, unit=True):
        v = self.values.get(role)
        return "–" if v is None else f"{v}"

    def code(self, role):
        return self.codes.get(role)


def test_svg_is_valid_and_shows_values_and_codes():
    svg = schematic_svg(
        Fake({"compressor_hz": 54, "supply_temp": 39.4, "priority": PRIO_HW, "defrosting": 1}, {"supply_temp": "BT25"})
    )
    ET.fromstring(svg)
    assert "BT25 aanvoer" in svg and "39.4" in svg and "54 Hz" in svg and "ONTDOOIEN" in svg
    assert 'class="flow"' in svg


def test_svg_without_any_data():
    svg = schematic_svg(Fake({}))
    ET.fromstring(svg)
    assert 'class="flow"' not in svg and "ONTDOOIEN" not in svg


def test_legend_lists_only_present_sensors():
    from heatzie.ui.schematic import legend_html

    html = legend_html(
        Fake(
            {"discharge_temp": 80, "supply_temp": 40},
            {"discharge_temp": "EB101-BT14", "supply_temp": "BT25", "return_temp": "BT71"},
        )
    )
    assert "EB101-BT14" in html and "Persgas" in html and "BT25" in html
    assert "BT71" not in html  # no value, so not listed
    assert "Legenda" in html and "Koudemiddel" in html


def test_elk_during_defrost_is_marked():
    both = schematic_svg(Fake({"compressor_hz": 60, "defrosting": 1, "aux_heater": 2}))
    ET.fromstring(both)
    assert "tijdens ontdooien" in both and "2 trappen" in both
    assert "tijdens ontdooien" not in schematic_svg(Fake({"compressor_hz": 60, "aux_heater": 2}))
    assert "tijdens ontdooien" not in schematic_svg(Fake({"compressor_hz": 60, "defrosting": 1, "aux_heater": 0}))


def test_dots_and_valve_are_drawn_on_top_of_what_they_connect():
    svg = schematic_svg(Fake({"compressor_hz": 60}))
    # Refrigerant dots after the evaporator and condenser, not hidden behind them.
    assert svg.index('cx="145" cy="110"') > svg.index('<rect x="115" y="85"')
    assert svg.index('cx="355" cy="330"') > svg.index('<rect x="355" y="85"')
    # The three-way valve after the pipes to the heating and the boiler, so none runs through it.
    valve = svg.index('d="M700 110 L686 102')
    assert valve > svg.index('d="M714 110 H800"') and valve > svg.index('d="M700 124 V205"')
    assert 'd="M385 110 H700"' not in svg

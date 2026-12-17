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

    def sensor(self, role, code):
        # A role may list several codes, "BT25,BT63", each read with the same value.
        for full in (self.codes.get(role) or "").split(","):
            if full and full.rsplit("-", 1)[-1] == code and role in self.values:
                return full, self.text(role)
        return None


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


def _x_of(svg, label):
    i = svg.index(f">{label}<")
    return float(svg[svg.rindex('x="', 0, i) + 3 :].split('"', 1)[0])


def test_supply_and_return_sensors_sit_where_they_are_mounted():
    svg = schematic_svg(
        Fake({"supply_temp": 40, "return_temp": 33}, {"supply_temp": "BT25,BT63", "return_temp": "BT71"})
    )
    ET.fromstring(svg)
    # BT63 between the additional heater and the three-way valve; BT25 between the valve and the heating.
    assert 574 < _x_of(svg, "BT63 na ELK") < 700 < _x_of(svg, "BT25 aanvoer") < 800
    # BT71 on the heating return, right of where the boiler return (x 700) joins it.
    assert _x_of(svg, "BT71 retour") > 700


def test_supply_without_known_codes_still_shows():
    svg = schematic_svg(Fake({"supply_temp": 41}, {"supply_temp": "BT2"}))
    assert "BT2 aanvoer" in svg and "BT63" not in svg and "BT25" not in svg


def test_charge_pump_is_drawn_instead_of_the_controllers_pump():
    from heatzie.ui.schematic import legend_html, pump_role

    data = Fake(
        {"compressor_hz": 40, "pump_speed": 0, "charge_pump_speed": 72, "compressor_current": 6.5},
        {"pump_speed": "EB100", "charge_pump_speed": "EB101-GP12"},
    )
    assert pump_role(data) == "charge_pump_speed"
    svg = schematic_svg(data)
    ET.fromstring(svg)
    assert "GP12 72" in svg and "6.5" in svg
    legend = legend_html(data)
    assert "EB101-GP12" in legend and "EB100" not in legend
    assert pump_role(Fake({"pump_speed": 50})) == "pump_speed"


def test_no_defrost_countdown_without_a_value():
    svg = schematic_svg(Fake({"compressor_hz": 25, "time_to_defrost": None}))
    assert "volgende ontdooiing" not in svg
    assert "volgende ontdooiing over 42" in schematic_svg(Fake({"compressor_hz": 25, "time_to_defrost": 42}))


def test_pump_without_priority_circulates_through_the_heating():
    # Priority "off" (10) with the charge pump running: the water passes the valve's rest position to the
    # heating instead of stopping at the valve, but the radiators do not show as heating.
    svg = schematic_svg(Fake({"compressor_hz": 0, "priority": 10, "charge_pump_speed": 100}))
    ET.fromstring(svg)
    heat_pipe = svg.index('d="M714 110 H800"')
    assert 'class="flow"' in svg[heat_pipe : heat_pipe + 300]
    assert "#ffc9c9" not in svg[svg.index('<rect x="800" y="85"') :]
    boiler_pipe = svg.index('d="M700 124 V205"')
    assert 'class="flow"' not in svg[boiler_pipe : boiler_pipe + 200]
    # With the pump off nothing flows to the heating.
    idle = schematic_svg(Fake({"priority": 10, "charge_pump_speed": 0}))
    assert 'class="flow"' not in idle


def _flows(svg, path):
    i = svg.index(f'd="{path}"')
    return 'class="flow"' in svg[i : i + 300]


HEAT_PIPE, BOILER_PIPE = "M714 110 H800", "M700 124 V205"


def test_valve_position_decides_the_branch():
    # QN10 towards the boiler while the priority still says heating: the valve wins for where the water goes,
    # and the radiators do not show as heating.
    svg = schematic_svg(
        Fake({"compressor_hz": 40, "priority": 30, "dhw_valve": 1, "charge_pump_speed": 60}, {"dhw_valve": "QN10"})
    )
    ET.fromstring(svg)
    assert _flows(svg, BOILER_PIPE) and not _flows(svg, HEAT_PIPE)
    assert "#ffc9c9" not in svg[svg.index('<rect x="800" y="85"') :]
    assert ">QN10<" in svg and ">3-wegklep<" in svg
    # QN10 at rest while the priority says hot water: the water goes to the heating.
    svg = schematic_svg(Fake({"compressor_hz": 40, "priority": PRIO_HW, "dhw_valve": 0, "charge_pump_speed": 60}))
    assert _flows(svg, HEAT_PIPE) and not _flows(svg, BOILER_PIPE)


def test_valve_without_flow_draws_no_flow():
    svg = schematic_svg(Fake({"priority": 10, "dhw_valve": 1, "charge_pump_speed": 0}))
    assert 'class="flow"' not in svg


def test_without_valve_register_the_priority_decides():
    svg = schematic_svg(Fake({"compressor_hz": 40, "priority": PRIO_HW}))
    assert _flows(svg, BOILER_PIPE) and not _flows(svg, HEAT_PIPE)
    assert "QN10" not in svg and ">3-wegklep<" in svg

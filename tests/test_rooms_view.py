from pathlib import Path

from heatzie.profiles import load_profiles
from heatzie.ui import common as c
from heatzie.ui.views.rooms import card, humidity_note, rooms_now, temp_color

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
NOW = 1_000_000


class _Store:
    def series(self, ids, since):
        return []


def data(values: dict[str, tuple[int, float]]) -> c.Data:
    profile = load_profiles(["nibe/smo_s40", "zigbee2mqtt/example_rooms"], PROFILE_DIR)
    d = c.Data(_Store(), profile, {}, {})
    for name, regs in d.rooms().items():
        for kind, reg in regs.items():
            key = f"{name}_{kind}"
            if key in values:
                d.latest_values[reg.id] = values[key]
    return d


def test_rooms_now_with_fresh_stale_and_missing_values():
    d = data({"Woonkamer_temp": (NOW - 10, 21.0), "Woonkamer_humidity": (NOW - 10, 70.0), "Slaapkamer_temp": (0, 14.0)})
    by_name = {r.name: r for r in rooms_now(d, 600, NOW)}
    living = by_name["Woonkamer"]
    assert (living.temp, living.humidity, living.note, living.stale) == ("21,0 °C", "70 %", "vochtig", False)
    assert living.color == temp_color(21.0)
    assert by_name["Slaapkamer"].temp == "–" and by_name["Slaapkamer"].stale  # too old
    assert "Woonkamer" in card(living) and "vochtig" in card(living)


def test_colours_and_notes():
    assert temp_color(None) != temp_color(20.0) != temp_color(16.0) != temp_color(26.0)
    assert humidity_note(70) == "vochtig" and humidity_note(30) == "droog" and humidity_note(50) == ""

from pathlib import Path

import pytest

from heatzie.profiles import load_profiles
from heatzie.profiles.house import (
    EXAMPLE_HOUSE,
    GROUND,
    Floor,
    House,
    Room,
    effective_house,
    guess_kind,
    house_from_sensors,
    load_house,
    save_house,
)
from heatzie.profiles.rooms import RoomSensor

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
UP = "Eerste verdieping"


def house(*rooms: Room) -> House:
    return House((Floor(GROUND, 0), Floor(UP, 1), Floor("Zolder", 2)), rooms)


def test_order_puts_the_main_room_first_then_floors_bottom_up():
    h = house(
        Room("Slaapkamer Jan", UP, "s1"),
        Room("Woonkamer", GROUND, "w"),
        Room("Keuken", GROUND),
        Room("Werkkamer", "Zolder", "z", main=True),
    )
    assert [r.name for r in h.ordered_rooms()] == ["Werkkamer", "Woonkamer", "Keuken", "Slaapkamer Jan"]
    assert [s.device for s in h.sensors()] == ["z", "w", "s1"]  # the room without a sensor is not in the profile
    assert [f.name for f in h.floors_top_down()] == ["Zolder", UP, GROUND]
    assert h.floor_of("Keuken") == Floor(GROUND, 0)


@pytest.mark.parametrize(
    ("h", "problem"),
    [
        (House(), "minstens één verdieping"),
        (House((Floor("A", 0), Floor("A", 1))), "'A' staat er meer dan eens"),
        (House((Floor("A", 0), Floor("B", 0))), "niveau 0"),
        (house(Room("Hal", "Kelder")), "niet bestaat"),
        (house(Room("Hal", GROUND), Room("Hal", UP)), "kamer 'Hal'"),
        (house(Room("Hal", GROUND, "x"), Room("Overloop", UP, "x")), "sensor 'x'"),
        (house(Room("A", GROUND, main=True), Room("B", UP, main=True)), "hoofdkamer"),
        (house(Room(" ", GROUND)), "naam nodig"),
    ],
)
def test_problems(h, problem):
    assert any(problem in p for p in h.problems()), h.problems()


def test_example_house_is_fine():
    assert EXAMPLE_HOUSE.problems() == []


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Slaapkamer Jan", "slaapkamer"),
        ("Badkamer boven", "badkamer"),
        ("Zolder", "zolder"),
        ("Bijkeuken", "keuken"),
        ("Serre", "overig"),
        ("Kinderkamer Eva", "kinderkamer"),
    ],
)
def test_guess_kind(name, kind):
    assert guess_kind(name) == kind


def test_kind_and_comfort():
    assert Room("Kamer Jan", GROUND, kind="slaapkamer").comfort == (15.5, 19.0)
    assert Room("Slaapkamer", GROUND).room_kind == "slaapkamer"
    assert Room("Garage", GROUND).comfort is None


def test_save_and_load(tmp_path):
    h = house(Room("Woonkamer", GROUND, "w", main=True, kind="woonkamer"), Room("Hal", GROUND, humidity=False))
    assert load_house(tmp_path) is None
    save_house(tmp_path, h)
    assert load_house(tmp_path) == h
    (tmp_path / "house.json").write_text("{not json")
    assert load_house(tmp_path) is None


def test_house_from_sensors_puts_every_room_on_the_ground_floor():
    h = house_from_sensors([RoomSensor("a", "Woonkamer"), RoomSensor("b", "Badkamer"), RoomSensor("c", "Woonkamer")])
    assert [(r.name, r.floor, r.device, r.main) for r in h.rooms] == [
        ("Woonkamer", GROUND, "a", True),
        ("Badkamer", GROUND, "b", False),
    ]


def test_effective_house(tmp_path):
    profile = load_profiles(["nibe/smo_s40", "zigbee2mqtt/example_rooms"], PROFILE_DIR, include_user=False)
    assert effective_house(tmp_path, profile, simulate=True) == EXAMPLE_HOUSE
    assert {r.floor for r in effective_house(tmp_path, profile).rooms} == {GROUND}
    # A saved house wins; a sensor it does not know is added to the lowest floor.
    save_house(tmp_path, House((Floor(UP, 1), Floor("Kelder", -1)), (Room("Woonkamer", UP, "Woonkamer"),)))
    rooms = {r.name: r.floor for r in effective_house(tmp_path, profile).rooms}
    assert rooms == {"Woonkamer": UP, "Slaapkamer": "Kelder", "Badkamer": "Kelder"}


def test_edited_tables_become_a_house():
    import pandas as pd

    from heatzie.ui.views.settings import edited_house

    floors = pd.DataFrame(
        [
            {"Verdieping": " Zolder ", "Niveau": 2},
            {"Verdieping": GROUND, "Niveau": 0},
            {"Verdieping": None, "Niveau": None},
        ]
    )
    rooms = pd.DataFrame(
        [
            {
                "Kamer": "Slaapkamer Jan",
                "Soort": None,
                "Verdieping": "Zolder",
                "Sensor": "s1",
                "Temperatuur": True,
                "Luchtvochtigheid": None,
                "Hoofdkamer": None,
            },
            {
                "Kamer": "Garage",
                "Soort": "garage",
                "Verdieping": GROUND,
                "Sensor": "",
                "Temperatuur": False,
                "Luchtvochtigheid": False,
                "Hoofdkamer": False,
            },
            {
                "Kamer": None,
                "Soort": None,
                "Verdieping": None,
                "Sensor": None,
                "Temperatuur": None,
                "Luchtvochtigheid": None,
                "Hoofdkamer": None,
            },
        ]
    )
    h = edited_house(floors, rooms)
    assert h.floors == (Floor("Zolder", 2), Floor(GROUND, 0))
    assert h.rooms == (
        Room("Slaapkamer Jan", "Zolder", "s1", True, True, False, "slaapkamer"),
        Room("Garage", GROUND, None, False, False, False, "garage"),
    )
    assert h.problems() == []
    assert [s.device for s in h.sensors()] == ["s1"]

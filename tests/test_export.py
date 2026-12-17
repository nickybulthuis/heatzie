from pathlib import Path

import pytest
import yaml

from heatzie.profiles import load_profiles, merge_profiles
from heatzie.profiles.export import (
    CONFIRMED,
    DIFFERENT,
    MISSING,
    MOVED,
    UNCERTAIN,
    ExportError,
    compare,
    override_yaml,
    parse_export,
    sensor_code,
    sensor_codes,
)
from heatzie.profiles.model import Function

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
HEADER = "Title\tRegister type\tRegister\tDivision factor\tUnit\tSize of variable\tMin value\tMax value\tDefault value"

# Rows in the layout of an S-series register export.
EXPORT = "\n".join(
    [
        HEADER,
        "Current outdoor temperature (BT1)\tMODBUS_INPUT_REGISTER\t1\t10\t°C\ts16\t0\t0\t0",
        "Hot water top (BT7)\tMODBUS_INPUT_REGISTER\t8\t10\t°C\ts16\t0\t0\t0",
        "Hot water charging (BT6)\tMODBUS_INPUT_REGISTER\t9\t10\t°C\ts16\t0\t0\t0",
        "Degree minutes\tMODBUS_HOLDING_REGISTER\t11\t10\tDM\ts32\t-30000\t30000\t0",
        "Hot water mode\tMODBUS_HOLDING_REGISTER\t56\t1\t\ts8\t0\t4\t1",
        "Operating mode (SG Ready)\tMODBUS_INPUT_REGISTER\t1911\t1\t\tu8\t0\t0\t0",
        "Date, periodic hot water\tMODBUS_HOLDING_REGISTER\t70\t1\t\tu32\t-\t-\t-",
        "Some coil\tMODBUS_COIL\t5\t1\t\tu8\t0\t1\t0",
    ]
)


def profile_from(tmp_path, registers):
    path = tmp_path / "p.yaml"
    path.write_text(
        yaml.safe_dump(
            {"profile": {"id": "t/p", "name": "p", "driver": "modbus_tcp"}, "registers": registers}, allow_unicode=True
        )
    )
    return merge_profiles([path])


def reg(id, name, address, function="input", type="s16", factor=10, unit="°C"):
    return {
        "id": id,
        "name": name,
        "address": address,
        "function": function,
        "type": type,
        "factor": factor,
        "unit": unit,
        "group": "g",
    }


def test_parse_s_series_export():
    rows = parse_export(EXPORT.encode("utf-8"))
    assert len(rows) == 7  # the coil is skipped
    bt1 = rows[0]
    assert (bt1.title, bt1.function, bt1.address, bt1.factor, bt1.unit, bt1.size) == (
        "Current outdoor temperature (BT1)",
        Function.INPUT,
        1,
        10.0,
        "°C",
        "s16",
    )
    dm = rows[3]
    assert dm.function is Function.HOLDING and dm.size == "s32" and dm.min == "-30000"
    assert rows[5].unit == "" and rows[5].size == "u8"
    assert rows[6].min == ""  # '-' means no value


def test_parse_handles_cp1252_and_bom():
    assert parse_export(EXPORT.encode("cp1252"))[0].unit == "°C"
    assert parse_export(("﻿" + EXPORT).encode("utf-8"))[0].address == 1


def test_parse_modbus_manager_style():
    text = "ModbusManager 1.0.9.0\nProduct: SMO 40\nDatabase: 1\n\n" + "\n".join(
        [
            "Title;Info;ID;Unit;Size;Factor;Min;Max;Default;Mode;Register type;Register",
        ]
    )
    # ModbusManager files have a different layout; without 'Register type' values it is rejected cleanly.
    with pytest.raises(ExportError):
        parse_export(text)


def test_parse_rejects_other_files():
    with pytest.raises(ExportError, match="header"):
        parse_export(b"just,some,csv\n1,2,3\n")


def test_size_codes():
    text = HEADER + "\nX (BT1)\tMODBUS_INPUT_REGISTER\t1\t10\t°C\t2\t0\t0\t0"
    assert parse_export(text)[0].size == "s16"


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("Boiler laden (BT6)", {"BT6"}),
        ("Retour buitendeel (EB101-BT3)", {"EB101-BT3", "BT3"}),
        ("Circulatiepomp (GP1)", {"GP1"}),
        ("Graadminuten", set()),
    ],
)
def test_sensor_codes(text, codes):
    assert sensor_codes(text) == codes


def test_sensor_code_prefers_most_specific():
    assert sensor_code("Retour buitendeel (EB101-BT3)") == "EB101-BT3"
    assert sensor_code("Graadminuten") is None


def test_compare_statuses(tmp_path):
    profile = profile_from(
        tmp_path,
        [
            reg("outdoor", "Buiten (BT1)", 1),  # same address, code matches
            reg("hw_charge", "Boiler laden (BT6)", 12),  # wrong address, BT6 is at 9
            reg("hw_top", "Boiler boven (BT7)", 9),  # address holds BT6: BT7 is at 8
            reg("dm", "Graadminuten", 11, "holding", "s16", 10, "DM"),  # no code, shape differs
            reg("sg", "SG Ready-stand", 1911, type="u8", factor=1, unit=""),  # no code, same shape
            reg("ghost", "Iets (BT99)", 500),  # nowhere
        ],
    )
    result = {c.register.id: c for c in compare(profile, parse_export(EXPORT))}
    assert result["outdoor"].status == CONFIRMED and result["outdoor"].changes == {}
    assert result["hw_charge"].status == MOVED and result["hw_charge"].changes == {"address": 9}
    assert result["hw_top"].status == MOVED and result["hw_top"].changes == {"address": 8}
    assert result["dm"].status == UNCERTAIN and result["dm"].changes == {"type": "s32"}
    assert result["sg"].status == UNCERTAIN and not result["sg"].proposed
    assert result["ghost"].status == MISSING and result["ghost"].suggestion is None


def test_compare_different_factor(tmp_path):
    profile = profile_from(tmp_path, [reg("outdoor", "Buiten (BT1)", 1, factor=100)])
    (c,) = compare(profile, parse_export(EXPORT))
    assert c.status == DIFFERENT and c.changes == {"factor": 10}


def test_override_yaml_merges_into_profile(tmp_path):
    base = load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILE_DIR, include_user=False)
    comps = compare(base, parse_export(EXPORT))
    # Degree minutes has no sensor code to compare, so it is not proposed; the user ticks it in the UI.
    assert not next(c for c in comps if c.register.id == "degree_minutes").proposed
    chosen = [c for c in comps if c.proposed or c.register.id == "degree_minutes"]
    extra = [r for r in parse_export(EXPORT) if r.title == "Date, periodic hot water"]
    text = override_yaml(chosen, extra, roles={("holding", 70): "heating_curve"})
    user = tmp_path / "user"
    user.mkdir()
    (user / "export.yaml").write_text(text)
    vendor = [PROFILE_DIR / "nibe" / "smo_s40.yaml", PROFILE_DIR / "nibe" / "s2060_6.yaml"]
    merged = merge_profiles([*vendor, user / "export.yaml"], PROFILE_DIR)
    regs = merged.by_id()
    assert regs["bt1_outdoor"].verified and regs["bt7_hw_top"].verified
    assert regs["degree_minutes"].verified  # holding 11, s32, factor 10 in both
    added = [r for r in merged.registers if r.group == "export"]
    assert len(added) == 1 and added[0].address == 70 and added[0].type.value == "u32"
    assert added[0].role == "heating_curve"
    # BT1 average (input 37) is not in this small export: it must not be moved onto BT1 itself.
    assert regs["bt1_outdoor_avg"].address == 37


def test_cli_write_keeps_previous_override_when_result_does_not_load(tmp_path, monkeypatch):
    """Moving 'a' onto the address of 'b' (absent from the export) gives an address conflict."""
    from heatzie.cli import main

    vendor = tmp_path / "profiles" / "t"
    vendor.mkdir(parents=True)
    (vendor / "p.yaml").write_text(
        yaml.safe_dump(
            {
                "profile": {"id": "t/p", "name": "p", "driver": "modbus_tcp"},
                "registers": [reg("a", "A (BT1)", 1), reg("b", "B (BT2)", 2)],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    user = tmp_path / "profiles" / "user"
    user.mkdir()
    target = user / "register_export.yaml"
    previous = "profile: {id: user/register_export, name: old}\nregisters: []\n"
    target.write_text(previous, encoding="utf-8")
    export = tmp_path / "export.txt"
    export.write_text(f"{HEADER}\nOutdoor (BT1)\tMODBUS_INPUT_REGISTER\t2\t10\t°C\ts16\t0\t0\t0\n", encoding="utf-8")
    monkeypatch.setenv("HEATZIE_PROFILE_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("HEATZIE_PROFILES", "t/p")
    monkeypatch.setenv("HEATZIE_DATA_DIR", str(tmp_path / "data"))

    assert main(["compare-export", str(export), "--write"]) == 2
    assert target.read_text(encoding="utf-8") == previous
    load_profiles(["t/p"], tmp_path / "profiles")  # still loads


def test_parse_dutch_export_with_soft_hyphens():
    """A pump set to Dutch writes 'Titel', 'Deel\u00adfactor', 'GRD MIN', 'dagen'."""
    rows = parse_export((Path(__file__).parent / "data" / "nibe_export_smo_s40_s2060_6_nl.tsv").read_bytes())
    by_address = {(r.function, r.address): r for r in rows}
    dm = by_address[(Function.HOLDING, 11)]
    assert (dm.title, dm.size, dm.factor, dm.unit) == ("Graadminuten", "s32", 10, "DM")
    assert (dm.min, dm.max) == ("-30000", "30000")
    assert by_address[(Function.HOLDING, 66)].unit == "days"
    assert by_address[(Function.HOLDING, 67)].size is None  # size '-'
    assert by_address[(Function.INPUT, 1)].unit == "°C"


def test_dutch_export_confirms_shipped_compressor_registers():
    rows = parse_export((Path(__file__).parent / "data" / "nibe_export_smo_s40_s2060_6_nl.tsv").read_bytes())
    merged = load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILE_DIR, include_user=False)
    status = {c.register.id: c.status for c in compare(merged, rows)}
    for rid in (
        "eb101_compressor_starts",
        "eb101_compressor_hours",
        "eb101_alarm",
        "eb101_bt28_outdoor",
        "gp1_pump_speed",
    ):
        assert status[rid] == CONFIRMED, rid
    assert status["sg_ready_state"] == MISSING


def test_a_register_read_in_watt_matches_the_export_in_kilowatt():
    rows = parse_export((Path(__file__).parent / "data" / "nibe_export_smo_s40_s2060_6_nl.tsv").read_bytes())
    merged = load_profiles(["nibe/smo_s40", "nibe/s2060_6"], PROFILE_DIR, include_user=False)
    power = next(c for c in compare(merged, rows) if c.register.id == "energy_log_power")
    assert power.register.unit == "W" and power.register.factor == 0.1
    assert power.status in (CONFIRMED, UNCERTAIN) and "factor" not in power.changes

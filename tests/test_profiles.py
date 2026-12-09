from pathlib import Path

import pytest
import yaml

from heatzie.profiles import ROLES, ProfileError, load_profiles, merge_profiles
from heatzie.profiles.model import ALLOWED_UNITS, WordOrder

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
SHIPPED = ["nibe/smo_s40", "nibe/s2060_6"]


def write(tmp_path: Path, name: str, registers: list[dict], **header) -> Path:
    path = tmp_path / f"{name}.yaml"
    head = {"id": f"test/{name}", "name": name, **header}
    path.write_text(yaml.safe_dump({"profile": head, "registers": registers}, allow_unicode=True))
    return path


def reg(id: str, address: int, **kw) -> dict:
    return {
        "id": id,
        "name": id,
        "address": address,
        "function": "input",
        "type": "s16",
        "factor": 10,
        "unit": "°C",
        "group": "temperatures",
        **kw,
    }


# --- shipped profiles -----------------------------------------------------------


@pytest.mark.parametrize("ref", SHIPPED)
def test_each_shipped_profile_is_valid_on_its_own(ref):
    merged = load_profiles([ref], PROFILE_DIR, include_user=False)
    assert merged.registers
    for r in merged.registers:
        assert r.unit in ALLOWED_UNITS
        assert r.role is None or r.role in ROLES


def test_shipped_combination_merges_without_conflicts():
    merged = load_profiles(SHIPPED, PROFILE_DIR, include_user=False)
    assert merged.driver == "modbus_tcp"
    assert merged.driver_options.port == 502
    assert merged.driver_options.word_order is WordOrder.LOW_FIRST
    for role in ("outdoor_temp", "degree_minutes", "compressor_hz", "dhw_top", "sg_ready_state", "aux_heater"):
        assert merged.by_role(role), f"no register provides {role}"


def test_shipped_registers_are_marked_unverified():
    # Nothing has been checked against a real pump yet; flip only after comparing with the USB export.
    merged = load_profiles(SHIPPED, PROFILE_DIR, include_user=False)
    assert not any(r.verified for r in merged.registers)


# --- validation -------------------------------------------------------------------


def test_duplicate_id_in_one_file(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1), reg("x", 2)], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="duplicate id"):
        merge_profiles([p])


def test_missing_field(tmp_path):
    entry = reg("x", 1)
    del entry["type"]
    p = write(tmp_path, "a", [entry], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="type"):
        merge_profiles([p])


def test_unknown_unit(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1, unit="degC")], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="unknown unit"):
        merge_profiles([p])


def test_unknown_role(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1, role="flux_capacitor")], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="unknown role"):
        merge_profiles([p])


def test_address_conflict(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1), reg("y", 1)], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="address conflict"):
        merge_profiles([p])


def test_32bit_register_occupies_two_addresses(tmp_path):
    p = write(tmp_path, "a", [reg("x", 10, type="s32"), reg("y", 11)], driver="modbus_tcp")
    with pytest.raises(ProfileError, match="address conflict"):
        merge_profiles([p])


def test_same_address_different_function_is_fine(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1), reg("y", 1, function="holding")], driver="modbus_tcp")
    assert len(merge_profiles([p]).registers) == 2


def test_missing_driver(tmp_path):
    p = write(tmp_path, "a", [reg("x", 1)])
    with pytest.raises(ProfileError, match="driver"):
        merge_profiles([p])


# --- merging ----------------------------------------------------------------------------


def test_later_profile_overrides_fields(tmp_path):
    base = write(tmp_path, "base", [reg("x", 1, role="outdoor_temp"), reg("y", 2)], driver="modbus_tcp")
    user = write(tmp_path, "user", [{"id": "x", "address": 5, "verified": True}])
    merged = merge_profiles([base, user]).by_id()
    assert merged["x"].address == 5
    assert merged["x"].verified is True
    assert merged["x"].role == "outdoor_temp"  # untouched fields survive


def test_disabled_removes_register(tmp_path):
    base = write(tmp_path, "base", [reg("x", 1), reg("y", 2)], driver="modbus_tcp")
    user = write(tmp_path, "user", [{"id": "y", "disabled": True}])
    assert [r.id for r in merge_profiles([base, user]).registers] == ["x"]


def test_override_can_create_conflict(tmp_path):
    base = write(tmp_path, "base", [reg("x", 1), reg("y", 2)], driver="modbus_tcp")
    user = write(tmp_path, "user", [{"id": "y", "address": 1}])
    with pytest.raises(ProfileError, match="address conflict"):
        merge_profiles([base, user])


def test_new_register_in_override_must_be_complete(tmp_path):
    base = write(tmp_path, "base", [reg("x", 1)], driver="modbus_tcp")
    user = write(tmp_path, "user", [{"id": "z", "address": 9}])
    with pytest.raises(ProfileError, match="'z'"):
        merge_profiles([base, user])


def test_driver_options_override(tmp_path):
    base = write(tmp_path, "base", [reg("x", 1)], driver="modbus_tcp")
    user = write(tmp_path, "user", [], driver_options={"word_order": "high_first"})
    assert merge_profiles([base, user]).driver_options.word_order is WordOrder.HIGH_FIRST


def test_role_order_first_wins(tmp_path):
    p = write(tmp_path, "a", [reg("a", 1, role="supply_temp"), reg("b", 2, role="supply_temp")], driver="modbus_tcp")
    assert [r.id for r in merge_profiles([p]).by_role("supply_temp")] == ["a", "b"]


def test_user_dir_is_applied_last(tmp_path):
    (tmp_path / "vendor").mkdir()
    (tmp_path / "user").mkdir()
    write(tmp_path / "vendor", "pump", [reg("x", 1)], driver="modbus_tcp")
    write(tmp_path / "user", "fix", [{"id": "x", "address": 3}])
    merged = load_profiles(["vendor/pump"], tmp_path)
    assert merged.by_id()["x"].address == 3
    assert merged.profile_ids == ["test/pump", "test/fix"]


def test_unknown_profile_reference(tmp_path):
    with pytest.raises(ProfileError, match="not found"):
        load_profiles(["nibe/does_not_exist"], tmp_path)

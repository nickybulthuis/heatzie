"""Register profile model, loading and merging.

A profile is a YAML file with a ``profile`` header and a list of ``registers``.
Several profiles are merged in order: a later register with an existing ``id``
updates that register field by field, so a user override only needs the fields
it changes (for example ``address`` and ``verified``). ``disabled: true`` drops
a register from the merged result.

A register is read either over Modbus (``address``, ``function``, ``type``) or
from an MQTT device (``device``: the topic after the base topic, such as a
Zigbee2MQTT friendly name; ``key``: the field in its message, ``value`` for a
bare number), for example a room sensor. ``room`` groups sensors by room.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from heatzie.profiles.roles import ROLES, SETTING_ROLES

ALLOWED_UNITS = {
    "",
    "°C",
    "K",
    "Hz",
    "W",
    "kW",
    "kWh",
    "A",
    "V",
    "%",
    "h",
    "min",
    "s",
    "days",
    "DM",
    "l/min",
    "bar",
    "rpm",
}


METER_DEVICE = "homewizard"  # device of the registers read from the external kWh meter, not from MQTT


class ProfileError(ValueError):
    """Raised when a profile cannot be loaded or is inconsistent."""


class Function(StrEnum):
    INPUT = "input"  # Modbus FC04
    HOLDING = "holding"  # Modbus FC03


class RegType(StrEnum):
    U8 = "u8"
    S8 = "s8"
    U16 = "u16"
    S16 = "s16"
    U32 = "u32"
    S32 = "s32"

    @property
    def words(self) -> int:
        return 2 if self in (RegType.U32, RegType.S32) else 1

    @property
    def signed(self) -> bool:
        return self.value.startswith("s")

    @property
    def bits(self) -> int:
        return int(self.value[1:])


class WordOrder(StrEnum):
    LOW_FIRST = "low_first"
    HIGH_FIRST = "high_first"


class Register(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    name: str
    # Modbus
    address: int | None = Field(default=None, ge=0, le=65535)
    function: Function | None = None
    type: RegType | None = None
    # MQTT
    device: str | None = None
    key: str | None = None
    room: str | None = None

    factor: float = Field(default=1, gt=0)
    unit: str = ""
    group: str
    role: str | None = None
    enum: dict[int, str] | None = None
    verified: bool = False
    setting: bool = False  # a setting of the pump, not a measurement (implied by a role in SETTING_ROLES)
    writable: bool = False
    source: str | None = None
    note: str | None = None

    @field_validator("unit")
    @classmethod
    def _known_unit(cls, v: str) -> str:
        if v not in ALLOWED_UNITS:
            raise ValueError(f"unknown unit {v!r}; allowed: {sorted(ALLOWED_UNITS)}")
        return v

    @field_validator("role")
    @classmethod
    def _known_role(cls, v: str | None) -> str | None:
        if v is not None and v not in ROLES:
            raise ValueError(f"unknown role {v!r}; add it to heatzie.profiles.roles.ROLES first")
        return v

    @model_validator(mode="after")
    def _one_source(self) -> Register:
        modbus = {"address": self.address, "function": self.function, "type": self.type}
        if self.device is not None or self.key is not None:
            if not (self.device and self.key):
                raise ValueError("an MQTT register needs both device and key")
            if any(v is not None for v in modbus.values()):
                raise ValueError("a register has either device and key (MQTT) or address, function and type (Modbus)")
            if self.writable:
                raise ValueError("MQTT registers are read-only")
        else:
            missing = [name for name, v in modbus.items() if v is None]
            if missing:
                raise ValueError(f"missing {', '.join(missing)} (or device and key for an MQTT sensor)")
        return self

    @property
    def is_setting(self) -> bool:
        return self.setting or self.role in SETTING_ROLES

    @property
    def is_meter(self) -> bool:
        """Read from the external kWh meter (a device/key register like a room sensor, but over HTTP)."""
        return self.device == METER_DEVICE

    @property
    def is_mqtt(self) -> bool:
        return self.device is not None

    @property
    def span(self) -> range:
        """Modbus addresses this register occupies; none for an MQTT register."""
        if self.address is None or self.type is None:
            return range(0)
        return range(self.address, self.address + self.type.words)

    @property
    def where(self) -> str:
        """Where the value comes from, for tables: 'input 1', or 'Woonkamer · temperature'."""
        if self.is_mqtt:
            return f"{self.device} · {self.key}"
        return f"{self.function.value if self.function else '?'} {self.address}"


class DriverOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    port: int = 502
    unit_id: int = 1
    timeout: float = 3.0
    retries: int = 1
    word_order: WordOrder = WordOrder.LOW_FIRST
    pause_between_reads: float = 0.05
    # Raw 16-bit value the device returns for a missing sensor (NIBE: 0x8000).
    missing_value: int | None = -32768


class Refrigerant(BaseModel):
    """The refrigerant of the heat pump and how its pressure sensors read (overpressure or absolute)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    pressure: Literal["gauge", "absolute"]

    @field_validator("name")
    @classmethod
    def _known(cls, v: str) -> str:
        from heatzie.refrigerant import TABLES

        if v not in TABLES:
            raise ValueError(f"unknown refrigerant {v!r}; known: {', '.join(TABLES)}")
        return v


class ProfileHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    vendor: str | None = None
    driver: str | None = None
    driver_options: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    note: str | None = None
    refrigerant: Refrigerant | None = None


class MergedProfile(BaseModel):
    """The result of merging one or more profile files."""

    model_config = ConfigDict(frozen=True)

    profile_ids: list[str]
    driver: str
    driver_options: DriverOptions
    registers: list[Register]
    refrigerant: Refrigerant | None = None

    @model_validator(mode="after")
    def _check_conflicts(self) -> MergedProfile:
        check_register_conflicts(self.registers)
        return self

    def by_id(self) -> dict[str, Register]:
        return {r.id: r for r in self.registers}

    def by_role(self, role: str) -> list[Register]:
        """All registers with this role, in profile order (first one that answers wins)."""
        return [r for r in self.registers if r.role == role]

    @property
    def modbus_registers(self) -> list[Register]:
        return [r for r in self.registers if not r.is_mqtt]

    @property
    def mqtt_registers(self) -> list[Register]:
        return [r for r in self.registers if r.is_mqtt]


def check_register_conflicts(registers: list[Register]) -> None:
    seen_ids: set[str] = set()
    occupied: dict[tuple[Function | None, int], str] = {}
    fields: dict[tuple[str, str], str] = {}
    errors: list[str] = []
    for reg in registers:
        if reg.id in seen_ids:
            errors.append(f"duplicate id {reg.id!r}")
        seen_ids.add(reg.id)
        for addr in reg.span:  # empty for MQTT registers
            other = occupied.get((reg.function, addr))
            if other is not None and other != reg.id:
                errors.append(
                    f"address conflict: {reg.id!r} and {other!r} both use {reg.function.value} register {addr}"
                )
            occupied[(reg.function, addr)] = reg.id
        if reg.device and reg.key:
            other = fields.get((reg.device, reg.key))
            if other is not None:
                errors.append(f"MQTT conflict: {reg.id!r} and {other!r} both read {reg.key!r} of {reg.device!r}")
            fields[(reg.device, reg.key)] = reg.id
    if errors:
        raise ProfileError("; ".join(errors))


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ProfileError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"{path}: expected a mapping at the top level")
    return data


def load_profile_file(path: Path) -> tuple[ProfileHeader, list[dict[str, Any]]]:
    """Load one profile file. Register entries stay raw dicts so overrides can be partial."""
    data = _read_yaml(path)
    try:
        header = ProfileHeader.model_validate(data.get("profile") or {})
    except ValidationError as exc:
        raise ProfileError(f"{path}: invalid profile header: {exc}") from exc
    entries = data.get("registers") or []
    if not isinstance(entries, list):
        raise ProfileError(f"{path}: 'registers' must be a list")
    ids: set[str] = set()
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or "id" not in entry:
            raise ProfileError(f"{path}: register #{i} has no id")
        if entry["id"] in ids:
            raise ProfileError(f"{path}: duplicate id {entry['id']!r}")
        ids.add(entry["id"])
    return header, entries


def available_profiles(profile_dir: Path) -> list[tuple[str, str]]:
    """Selectable profiles as (reference, name), e.g. ("nibe/smo_s40", "NIBE SMO S40 ...").

    Driver definitions and user overrides are not selectable: overrides are always applied.
    Profiles without a driver (example room sensors) are not either."""
    found = []
    for path in sorted(profile_dir.glob("*/*.yaml")):
        if path.parent.name in ("drivers", "user"):
            continue
        ref = f"{path.parent.name}/{path.stem}"
        try:
            header, _ = load_profile_file(path)
            if header.driver is None:  # not a heat pump profile (room sensor examples)
                continue
            found.append((ref, header.name))
        except ProfileError:
            found.append((ref, f"{ref} (ongeldig)"))
    return found


def resolve_profile_path(ref: str, profile_dir: Path) -> Path:
    path = Path(ref)
    if path.suffix not in (".yaml", ".yml"):
        path = profile_dir / f"{ref}.yaml"
    elif not path.is_absolute():
        path = profile_dir / path
    if not path.is_file():
        raise ProfileError(f"profile {ref!r} not found at {path}")
    return path


def merge_profiles(paths: list[Path], profile_dir: Path | None = None) -> MergedProfile:
    if not paths:
        raise ProfileError("no profiles selected")
    raw: dict[str, dict[str, Any]] = {}
    origin: dict[str, Path] = {}
    profile_ids: list[str] = []
    driver: str | None = None
    driver_options: dict[str, Any] = {}
    refrigerant: Refrigerant | None = None

    for path in paths:
        header, entries = load_profile_file(path)
        profile_ids.append(header.id)
        if header.driver:
            if driver and header.driver != driver:
                raise ProfileError(f"{path}: driver {header.driver!r} conflicts with {driver!r}")
            driver = header.driver
        driver_options.update(header.driver_options)
        refrigerant = header.refrigerant or refrigerant
        for entry in entries:
            rid = entry["id"]
            if entry.get("disabled"):
                raw.pop(rid, None)
                continue
            raw[rid] = {**raw.get(rid, {}), **entry}
            origin[rid] = path

    if driver is None:
        raise ProfileError("none of the selected profiles names a driver")

    base_options: dict[str, Any] = {}
    if profile_dir is not None:
        driver_file = profile_dir / "drivers" / f"{driver}.yaml"
        if driver_file.is_file():
            base_options = _read_yaml(driver_file).get("options") or {}

    registers: list[Register] = []
    errors: list[str] = []
    for rid, entry in raw.items():
        try:
            registers.append(Register.model_validate(entry))
        except ValidationError as exc:
            problems = ", ".join(f"{'.'.join(map(str, e['loc'])) or 'register'}: {e['msg']}" for e in exc.errors())
            errors.append(f"{origin[rid].name} register {rid!r}: {problems}")
    if errors:
        raise ProfileError("; ".join(errors))

    try:
        return MergedProfile(
            profile_ids=profile_ids,
            driver=driver,
            driver_options=DriverOptions.model_validate({**base_options, **driver_options}),
            registers=registers,
            refrigerant=refrigerant,
        )
    except ValidationError as exc:
        raise ProfileError(str(exc)) from exc


def load_profiles(refs: list[str], profile_dir: Path, include_user: bool = True) -> MergedProfile:
    """Resolve profile references like ``nibe/smo_s40`` and merge them, user overrides last."""
    paths = [resolve_profile_path(ref, profile_dir) for ref in refs]
    if include_user:
        user_dir = profile_dir / "user"
        if user_dir.is_dir():
            paths += sorted(p for p in user_dir.glob("*.y*ml") if p.is_file())
    return merge_profiles(paths, profile_dir)

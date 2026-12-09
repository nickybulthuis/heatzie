"""Register profile model, loading and merging.

A profile is a YAML file with a ``profile`` header and a list of ``registers``.
Several profiles are merged in order: a later register with an existing ``id``
updates that register field by field, so a user override only needs the fields
it changes (for example ``address`` and ``verified``). ``disabled: true`` drops
a register from the merged result.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from heatzie.profiles.roles import ROLES

ALLOWED_UNITS = {"", "°C", "K", "Hz", "W", "kW", "kWh", "A", "V", "%", "h", "min", "s", "days", "DM", "l/min", "bar"}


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
    address: int = Field(ge=0, le=65535)
    function: Function
    type: RegType
    factor: float = Field(default=1, gt=0)
    unit: str = ""
    group: str
    role: str | None = None
    enum: dict[int, str] | None = None
    verified: bool = False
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

    @property
    def span(self) -> range:
        return range(self.address, self.address + self.type.words)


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


class ProfileHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    vendor: str | None = None
    driver: str | None = None
    driver_options: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    note: str | None = None


class MergedProfile(BaseModel):
    """The result of merging one or more profile files."""

    model_config = ConfigDict(frozen=True)

    profile_ids: list[str]
    driver: str
    driver_options: DriverOptions
    registers: list[Register]

    @model_validator(mode="after")
    def _check_conflicts(self) -> MergedProfile:
        check_register_conflicts(self.registers)
        return self

    def by_id(self) -> dict[str, Register]:
        return {r.id: r for r in self.registers}

    def by_role(self, role: str) -> list[Register]:
        """All registers with this role, in profile order (first one that answers wins)."""
        return [r for r in self.registers if r.role == role]


def check_register_conflicts(registers: list[Register]) -> None:
    seen_ids: set[str] = set()
    occupied: dict[tuple[Function, int], str] = {}
    errors: list[str] = []
    for reg in registers:
        if reg.id in seen_ids:
            errors.append(f"duplicate id {reg.id!r}")
        seen_ids.add(reg.id)
        for addr in reg.span:
            other = occupied.get((reg.function, addr))
            if other is not None and other != reg.id:
                errors.append(
                    f"address conflict: {reg.id!r} and {other!r} both use {reg.function.value} register {addr}"
                )
            occupied[(reg.function, addr)] = reg.id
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

    Driver definitions and user overrides are not selectable: overrides are always applied."""
    found = []
    for path in sorted(profile_dir.glob("*/*.yaml")):
        if path.parent.name in ("drivers", "user"):
            continue
        ref = f"{path.parent.name}/{path.stem}"
        try:
            header, _ = load_profile_file(path)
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

    for path in paths:
        header, entries = load_profile_file(path)
        profile_ids.append(header.id)
        if header.driver:
            if driver and header.driver != driver:
                raise ProfileError(f"{path}: driver {header.driver!r} conflicts with {driver!r}")
            driver = header.driver
        driver_options.update(header.driver_options)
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

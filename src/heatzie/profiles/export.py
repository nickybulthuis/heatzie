"""Read a NIBE register export and compare it with the active profile.

The S-series pumps export their Modbus register list to USB as a tab-separated
text file with the header::

    Title  Register type  Register  Division factor  Unit  Size of variable  Min value  Max value  Default value

or, on a pump set to Dutch, ``Titel  Type register  Register  Deelfactor  Eenheid  Grootte van variabele ...``
(sometimes with soft hyphens inside the words).

where Register type is MODBUS_INPUT_REGISTER / MODBUS_HOLDING_REGISTER and
Register is the wire address. NIBE ModbusManager (F-series) writes a similar
list separated by ';' after a few preamble lines; both are accepted. This
export is the source of truth for the user's own pump.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from heatzie.profiles.model import (
    ALLOWED_UNITS,
    Function,
    MergedProfile,
    ProfileError,
    Register,
    RegType,
    load_profiles,
)

_FUNCTIONS = {
    "MODBUS_INPUT_REGISTER": Function.INPUT,
    "MODBUS_HOLDING_REGISTER": Function.HOLDING,
}
_SIZE_CODES = {"1": "s8", "2": "s16", "3": "s32", "4": "u8", "5": "u16", "6": "u32"}
_HEADER_ALIASES = {
    "title": "title",
    "register type": "type",
    "register": "register",
    "division factor": "factor",
    "factor": "factor",
    "unit": "unit",
    "size of variable": "size",
    "size": "size",
    "min value": "min",
    "max value": "max",
    "default value": "default",
    # Dutch export
    "titel": "title",
    "type register": "type",
    "deelfactor": "factor",
    "eenheid": "unit",
    "grootte van variabele": "size",
    "min. waarde": "min",
    "max. waarde": "max",
    "standaardwaarde": "default",
}
# Units in the export that HeatZIE spells differently; anything else unknown becomes "".
_UNIT_ALIASES = {"grd min": "DM", "gm": "DM", "dagen": "days", "dag": "days", "rpm": "rpm"}
_SOFT_HYPHEN = "\u00ad"
_CODE_RE = re.compile(r"\b(?:[A-Z]{2}\d{2,3}-)?(?:BT|BE|BF|BP|GP|QN|EB|EP|AZ|AA)\d{1,3}\b")


class ExportError(ValueError):
    pass


@dataclass(frozen=True)
class ExportRow:
    title: str
    function: Function
    address: int
    factor: float
    unit: str
    size: str | None  # s8..u32, None when unknown
    min: str = ""
    max: str = ""
    default: str = ""

    @property
    def writable(self) -> bool:
        return self.function is Function.HOLDING

    @property
    def codes(self) -> set[str]:
        return sensor_codes(self.title)


def sensor_codes(text: str) -> set[str]:
    """Component codes as used on the pump and in forums: BT1, BT6, EB101-BT28, GP1, ...

    A prefixed code (EB101-BT28) also yields its last part (BT28)."""
    found: set[str] = set()
    for match in _CODE_RE.findall(text.upper()):
        found.add(match)
        if "-" in match:
            found.add(match.split("-")[-1])
    return found


def sensor_code(text: str) -> str | None:
    """The most specific code in a name, e.g. 'Retour buitendeel (EB101-BT3)' -> 'EB101-BT3'."""
    matches = _CODE_RE.findall(text.upper())
    return max(matches, key=len) if matches else None


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExportError("cannot decode the file")  # pragma: no cover - latin-1 decodes anything


def parse_export(data: bytes | str) -> list[ExportRow]:
    text = _decode(data) if isinstance(data, bytes) else data
    text = text.replace("Â°", "°").replace(_SOFT_HYPHEN, "")  # double-encoded degree sign, soft hyphens
    lines = text.splitlines()
    header_at = next(
        (
            i
            for i, line in enumerate(lines[:20])
            if ("title" in line.lower() or "titel" in line.lower()) and "register" in line.lower()
        ),
        None,
    )
    if header_at is None:
        raise ExportError("no header with 'Title' (or 'Titel') and 'Register' found; is this a NIBE register export?")
    header_line = lines[header_at]
    delimiter = "\t" if "\t" in header_line else (";" if ";" in header_line else ",")
    reader = csv.reader(io.StringIO("\n".join(lines[header_at:])), delimiter=delimiter)
    header = [_HEADER_ALIASES.get(h.strip().strip('"').lower(), h.strip().lower()) for h in next(reader)]
    for required in ("title", "type", "register"):
        if required not in header:
            raise ExportError(f"column {required!r} missing in the header")

    rows: list[ExportRow] = []
    for raw in reader:
        if not any(cell.strip() for cell in raw):
            continue
        cells = {name: (raw[i].strip() if i < len(raw) else "") for i, name in enumerate(header)}
        function = _FUNCTIONS.get(cells["type"].upper())
        if function is None:
            continue  # coils, discrete inputs: not supported (read-only registers only)
        try:
            address = int(cells["register"])
            factor = float(cells.get("factor") or 1) or 1.0
        except ValueError:
            continue
        size = cells.get("size", "").lower()
        size = _SIZE_CODES.get(size, size)
        rows.append(
            ExportRow(
                title=cells["title"],
                function=function,
                address=address,
                factor=factor,
                unit=_unit(cells.get("unit", "")),
                size=size if size in {t.value for t in RegType} else None,
                min=_clean(cells.get("min", "")),
                max=_clean(cells.get("max", "")),
                default=_clean(cells.get("default", "")),
            )
        )
    if not rows:
        raise ExportError("the file contains no input or holding registers")
    return rows


def _unit(value: str) -> str:
    unit = _UNIT_ALIASES.get(value.lower(), value)
    return unit if unit in ALLOWED_UNITS else ""


def _clean(value: str) -> str:
    return "" if value == "-" else value


# --- comparison ------------------------------------------------------------------

CONFIRMED = "bevestigd"
DIFFERENT = "wijkt af"
MOVED = "ander adres"
UNCERTAIN = "titel controleren"
MISSING = "niet in export"


@dataclass
class Comparison:
    register: Register
    status: str
    at_address: ExportRow | None  # what the export has at the profile's address
    suggestion: ExportRow | None  # what the profile register should probably be
    reasons: list[str] = field(default_factory=list)

    @property
    def changes(self) -> dict[str, Any]:
        """Fields to put in a user override so the register matches the suggestion."""
        row = self.suggestion
        if row is None:
            return {}
        reg = self.register
        out: dict[str, Any] = {}
        if row.function is not reg.function:
            out["function"] = row.function.value
        if row.address != reg.address:
            out["address"] = row.address
        if row.size and row.size != reg.type.value:
            out["type"] = row.size
        if not _same_scale(reg, row):
            out["factor"] = int(row.factor) if row.factor.is_integer() else row.factor
        return out

    @property
    def proposed(self) -> bool:
        """Whether this comparison should be applied by default."""
        return self.status in (CONFIRMED, DIFFERENT, MOVED)


_KILO = {"kW": 1000.0, "kWh": 1000.0}


def _same_scale(reg: Register, row: ExportRow) -> bool:
    """Same value per raw unit. A profile may read a register in W where the export says kW: then its factor is
    1000 times smaller (kW / 100 equals W / 0.1)."""
    if row.factor == reg.factor:
        return True
    if not row.unit or row.unit.removeprefix("k") != reg.unit.removeprefix("k"):
        return False
    return abs(_KILO.get(row.unit, 1.0) / row.factor - _KILO.get(reg.unit, 1.0) / reg.factor) < 1e-9


def _same_shape(reg: Register, row: ExportRow) -> list[str]:
    reasons = []
    if row.size and row.size != reg.type.value:
        reasons.append(f"type {reg.type.value} → {row.size}")
    if not _same_scale(reg, row):
        reasons.append(f"factor {reg.factor:g} → {row.factor:g}")
    return reasons


def compare(profile: MergedProfile, rows: list[ExportRow]) -> list[Comparison]:
    by_address = {(r.function, r.address): r for r in rows}
    by_code: dict[str, list[ExportRow]] = {}
    for row in rows:
        for code in row.codes:
            by_code.setdefault(code, []).append(row)

    # Addresses held by another profile register that looks right there: a "moved"
    # suggestion must not land on them. A register whose address holds a different
    # sensor does not block it, so swapped addresses can still be resolved.
    def looks_right(r: Register) -> bool:
        row = by_address.get((r.function, r.address))
        if row is None:
            return False
        codes = sensor_codes(r.name)
        return bool(codes & row.codes) if codes else not _same_shape(r, row)

    # The export lists Modbus registers only; MQTT sensors have nothing to compare with.
    registers = profile.modbus_registers
    used = {(r.function, a): r.id for r in registers if looks_right(r) for a in r.span}

    results: list[Comparison] = []
    for reg in registers:
        codes = sensor_codes(reg.name)
        taken = {key for key, rid in used.items() if rid != reg.id}
        here = by_address.get((reg.function, reg.address))
        if here is not None:
            title_ok = None if not codes else bool(codes & here.codes)
            shape = _same_shape(reg, here)
            if title_ok is False:
                status, suggestion, reasons = UNCERTAIN, None, [f"op dit adres staat '{here.title}'"]
                moved = _find_by_code(reg, codes, by_code, taken)
                if moved is not None:
                    status, suggestion = MOVED, moved
                    reasons.append(f"'{moved.title}' staat op {moved.function.value} {moved.address}")
            elif title_ok is None and shape:
                status, suggestion, reasons = UNCERTAIN, here, [*shape, "titel niet te vergelijken"]
            elif title_ok is None:
                status, suggestion, reasons = UNCERTAIN, here, ["titel niet te vergelijken, controleer de omschrijving"]
            elif shape:
                status, suggestion, reasons = DIFFERENT, here, shape
            else:
                status, suggestion, reasons = CONFIRMED, here, []
        else:
            moved = _find_by_code(reg, codes, by_code, taken)
            if moved is not None:
                status, suggestion = MOVED, moved
                reasons = [f"'{moved.title}' staat op {moved.function.value} {moved.address}"]
            else:
                status, suggestion, reasons = MISSING, None, []
        results.append(Comparison(reg, status, here, suggestion, reasons))
    return results


def _find_by_code(
    reg: Register, codes: set[str], by_code: dict[str, list[ExportRow]], taken: set[tuple[Function, int]]
) -> ExportRow | None:
    """The one register elsewhere in the export with the same sensor code and unit, at a free address."""
    if not codes:
        return None
    # Prefer the most specific code (EB101-BT3 over BT3).
    for code in sorted(codes, key=len, reverse=True):
        candidates = [
            r
            for r in by_code.get(code, [])
            if (r.unit == reg.unit or not reg.unit) and (r.function, r.address) not in taken
        ]
        same_function = [r for r in candidates if r.function is reg.function]
        pick = same_function or candidates
        if len(pick) == 1:
            return pick[0]
    return None


def override_yaml(
    comparisons: list[Comparison],
    extra: list[ExportRow] | None = None,
    source: str = "USB register export",
    roles: dict[tuple[str, int], str] | None = None,
) -> str:
    """User profile with corrections (and optional extra registers) from the export.

    ``roles`` optionally assigns a role to extra registers, keyed by (function, address)."""
    today = date.today().isoformat()
    entries: list[dict[str, Any]] = []
    for comp in comparisons:
        if comp.suggestion is None:
            continue
        entries.append({"id": comp.register.id, **comp.changes, "verified": True, "source": f"{source} {today}"})
    existing = {c.register.id for c in comparisons}
    for row in extra or []:
        rid = _unique_id(row, existing)
        existing.add(rid)
        entry: dict[str, Any] = {
            "id": rid,
            "name": row.title,
            "address": row.address,
            "function": row.function.value,
            "type": row.size or "u16",
            "factor": int(row.factor) if row.factor.is_integer() else row.factor,
            "unit": row.unit,
            "group": "export",
            **({"role": role} if (role := (roles or {}).get((row.function.value, row.address))) else {}),
            "verified": True,
            "source": f"{source} {today}",
        }
        entries.append(entry)
    doc = {
        "profile": {"id": "user/register_export", "name": f"Correcties uit registerexport ({today})"},
        "registers": entries,
    }
    header = (
        "# Generated by HeatZIE from the pump's own register export.\n"
        "# Applied after the vendor profiles; edit or delete freely.\n"
    )
    return header + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def _unique_id(row: ExportRow, existing: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", row.title.lower()).strip("_")[:40] or "register"
    rid = f"x{row.address}_{base}" if not base[0].isalpha() else f"{base}_{row.address}"
    rid = re.sub(r"_+", "_", rid)
    n, candidate = 2, rid
    while candidate in existing:
        candidate, n = f"{rid}_{n}", n + 1
    return candidate


def write_override(target: Path, text: str, refs: list[str], profile_dir: Path) -> None:
    """Write a user override, but only keep it if the merged profile still loads.

    Raises ProfileError (after restoring the previous file, or removing the new
    one) when the profiles ``refs`` no longer load with it."""
    previous = target.read_text(encoding="utf-8") if target.exists() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    try:
        load_profiles(refs, profile_dir)
    except ProfileError:
        if previous is None:
            target.unlink()
        else:
            target.write_text(previous, encoding="utf-8")
        raise

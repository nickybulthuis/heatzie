"""Probe: try every register in the profile once and record which ones answer."""

from __future__ import annotations

import time

from heatzie.collector.decode import Decoded, decode
from heatzie.collector.drivers.base import Driver, DriverError
from heatzie.db.store import ProbeRow
from heatzie.profiles.model import MergedProfile, Register

FOUND, MISSING, NOT_FOUND, ERROR = "found", "missing", "not_found", "error"


def read_register(driver: Driver, profile: MergedProfile, reg: Register) -> tuple[list[int], Decoded]:
    """Read one register; returns the raw words and the decoded value. Raises DriverError."""
    words = driver.read(reg.function, reg.address, reg.type.words)
    opts = profile.driver_options
    return words, decode(reg, words, opts.word_order, opts.missing_value)


def probe(driver: Driver, profile: MergedProfile) -> list[ProbeRow]:
    now = int(time.time())
    rows: list[ProbeRow] = []
    for reg in profile.registers:
        status, words, value, error = ERROR, None, None, None
        try:
            words, decoded = read_register(driver, profile, reg)
            status = MISSING if decoded.missing else FOUND
            value = decoded.value
        except DriverError as exc:
            status = NOT_FOUND if exc.permanent else ERROR
            error = str(exc)
        rows.append(
            ProbeRow(
                id=reg.id,
                name=reg.name,
                role=reg.role,
                function=reg.function.value,
                address=reg.address,
                type=reg.type.value,
                unit=reg.unit,
                status=status,
                raw=words,
                value=value,
                error=error,
                probed_at=now,
            )
        )
    return rows

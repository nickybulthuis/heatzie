"""Probe: try every register in the profile once and record which ones answer."""

from __future__ import annotations

import time

from heatzie.collector.decode import Decoded, decode
from heatzie.collector.drivers.base import Driver, DriverError
from heatzie.collector.mqtt import RoomSource
from heatzie.db.store import ProbeRow
from heatzie.profiles.model import MergedProfile, Register

FOUND, MISSING, NOT_FOUND, ERROR = "found", "missing", "not_found", "error"


def read_register(
    driver: Driver | None, profile: MergedProfile, reg: Register, rooms: RoomSource | None = None
) -> tuple[list[int], Decoded]:
    """Read one register; returns the raw words (none for MQTT) and the decoded value. Raises DriverError."""
    if reg.is_mqtt:
        if rooms is None:
            raise DriverError(
                "geen kWh-meter ingesteld (HOMEWIZARD_HOST)"
                if reg.is_meter
                else "geen MQTT-broker ingesteld (MQTT_HOST)"
            )
        value = rooms.value(reg)
        return [], Decoded(raw=None, value=value, missing=value is None)
    if driver is None or reg.function is None or reg.address is None or reg.type is None:
        raise DriverError(f"{reg.id}: no heat pump connection")
    words = driver.read(reg.function, reg.address, reg.type.words)
    opts = profile.driver_options
    return words, decode(reg, words, opts.word_order, opts.missing_value)


def probe(driver: Driver | None, profile: MergedProfile, rooms: RoomSource | None = None) -> list[ProbeRow]:
    now = int(time.time())
    rows: list[ProbeRow] = []
    for reg in profile.registers:
        status, words, value, error = ERROR, None, None, None
        try:
            words, decoded = read_register(driver, profile, reg, rooms)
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
                function=("http" if reg.is_meter else "mqtt") if reg.is_mqtt else reg.function.value,  # type: ignore[union-attr]
                address=reg.address or 0,
                type="json" if reg.is_mqtt else reg.type.value,  # type: ignore[union-attr]
                unit=reg.unit,
                status=status,
                raw=words or None,
                value=value,
                error=error,
                probed_at=now,
            )
        )
    return rows

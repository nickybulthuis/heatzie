"""Read-only Modbus TCP driver. One client, sequential reads."""

from __future__ import annotations

import logging
import time

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from heatzie.collector.drivers.base import DriverError
from heatzie.profiles.model import DriverOptions, Function

log = logging.getLogger(__name__)

# Modbus exception codes that mean "this register does not exist here". A NIBE SMO S40 answers 1 (illegal function)
# for a register its firmware lacks, not 2 (illegal address): every register not in its register export did so.
_ILLEGAL_ADDRESS_CODES = {1, 2, 3}


class ModbusTcpDriver:
    name = "modbus_tcp"

    def __init__(self, host: str, options: DriverOptions):
        self.host = host
        self.options = options
        self._client = ModbusTcpClient(
            host,
            port=options.port,
            timeout=options.timeout,
            retries=options.retries,
        )

    def connect(self) -> None:
        where = f"{self.host}:{self.options.port}"
        log.info("modbus: connecting to %s (unit id %s)", where, self.options.unit_id)
        if not self._client.connect():
            raise DriverError(f"cannot connect to {where}")
        log.info("modbus: connected to %s", where)

    def close(self) -> None:
        self._client.close()

    def read(self, function: Function, address: int, count: int) -> list[int]:
        if not self._client.connected:
            log.info("modbus: connection lost, reconnecting")
            self.connect()
        reader = (
            self._client.read_input_registers if function is Function.INPUT else self._client.read_holding_registers
        )
        started = time.monotonic()
        try:
            result = reader(address, count=count, device_id=self.options.unit_id)
        except ModbusException as exc:
            log.debug(
                "modbus: read %s %s failed after %.2f s: %s", function.value, address, time.monotonic() - started, exc
            )
            raise DriverError(f"{function.value} {address}: {exc}") from exc
        finally:
            if self.options.pause_between_reads:
                time.sleep(self.options.pause_between_reads)
        if result.isError():
            code = getattr(result, "exception_code", None)
            log.debug("modbus: read %s %s: exception code %s", function.value, address, code)
            raise DriverError(
                f"{function.value} {address}: modbus exception {code}",
                permanent=code in _ILLEGAL_ADDRESS_CODES,
            )
        words = list(result.registers)
        log.debug(
            "modbus: read %s %s x%d -> %s (%.2f s)", function.value, address, count, words, time.monotonic() - started
        )
        return words

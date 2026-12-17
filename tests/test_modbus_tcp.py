import pytest

from heatzie.collector.drivers.base import DriverError
from heatzie.collector.drivers.modbus_tcp import ModbusTcpDriver
from heatzie.profiles.model import DriverOptions, Function


class _Error:
    def __init__(self, code):
        self.exception_code = code

    def isError(self):
        return True


class _Client:
    connected = True

    def __init__(self, code):
        self.code = code

    def read_input_registers(self, address, count, device_id):
        return _Error(self.code)

    read_holding_registers = read_input_registers


def _driver(code):
    driver = ModbusTcpDriver("pump.invalid", DriverOptions(pause_between_reads=0))
    driver._client = _Client(code)
    return driver


@pytest.mark.parametrize("code", [1, 2, 3])
def test_register_the_pump_lacks_is_permanent(code):
    # An SMO S40 answers exception 1 for registers its firmware does not have; the probe must mark those
    # "not found" so the collector stops reading them every poll.
    with pytest.raises(DriverError) as exc:
        _driver(code).read(Function.INPUT, 1911, 1)
    assert exc.value.permanent


def test_busy_pump_is_not_permanent():
    with pytest.raises(DriverError) as exc:
        _driver(6).read(Function.HOLDING, 97, 1)  # 6: server device busy, worth retrying
    assert not exc.value.permanent

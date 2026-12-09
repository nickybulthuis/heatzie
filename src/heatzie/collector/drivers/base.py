from __future__ import annotations

from typing import Protocol

from heatzie.profiles.model import Function


class DriverError(Exception):
    """A read failed. ``permanent`` means the register does not exist (no point retrying)."""

    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class Driver(Protocol):
    name: str

    def connect(self) -> None: ...

    def close(self) -> None: ...

    def read(self, function: Function, address: int, count: int) -> list[int]:
        """Return ``count`` raw 16-bit words or raise DriverError."""
        ...

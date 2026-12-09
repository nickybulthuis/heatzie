"""Turn raw 16-bit Modbus words into values and back (the simulator needs both)."""

from __future__ import annotations

from dataclasses import dataclass

from heatzie.profiles.model import Register, RegType, WordOrder


@dataclass(frozen=True)
class Decoded:
    raw: int | None  # signed/unsigned integer as stored in the device
    value: float | None  # raw / factor, None when the sensor is missing
    label: str | None = None  # enum label, if the register has a mapping
    missing: bool = False


def words_to_int(words: list[int], reg_type: RegType, word_order: WordOrder = WordOrder.LOW_FIRST) -> int:
    if len(words) != reg_type.words:
        raise ValueError(f"{reg_type.value} needs {reg_type.words} word(s), got {len(words)}")
    if any(not 0 <= w <= 0xFFFF for w in words):
        raise ValueError(f"words must be 16-bit unsigned: {words}")
    if reg_type.words == 2:
        low, high = (words[0], words[1]) if word_order is WordOrder.LOW_FIRST else (words[1], words[0])
        unsigned = (high << 16) | low
    else:
        unsigned = words[0]
    bits = reg_type.bits
    if bits == 8:
        unsigned &= 0xFF
    if reg_type.signed and unsigned >= 1 << (bits - 1):
        return unsigned - (1 << bits)
    return unsigned


def int_to_words(value: int, reg_type: RegType, word_order: WordOrder = WordOrder.LOW_FIRST) -> list[int]:
    bits = reg_type.bits
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if reg_type.signed else (0, (1 << bits) - 1)
    if not lo <= value <= hi:
        raise ValueError(f"{value} does not fit in {reg_type.value}")
    unsigned = value & ((1 << bits) - 1)
    if reg_type.words == 1:
        return [unsigned]
    low, high = unsigned & 0xFFFF, unsigned >> 16
    return [low, high] if word_order is WordOrder.LOW_FIRST else [high, low]


def decode(
    register: Register,
    words: list[int],
    word_order: WordOrder = WordOrder.LOW_FIRST,
    missing_value: int | None = -32768,
) -> Decoded:
    raw = words_to_int(words, register.type, word_order)
    if missing_value is not None and register.type is RegType.S16 and raw == missing_value:
        return Decoded(raw=raw, value=None, missing=True)
    value = raw / register.factor if register.factor != 1 else float(raw)
    label = None
    if register.enum is not None:
        label = register.enum.get(raw, f"onbekend ({raw})")
    return Decoded(raw=raw, value=value, label=label)


def encode(register: Register, value: float, word_order: WordOrder = WordOrder.LOW_FIRST) -> list[int]:
    return int_to_words(round(value * register.factor), register.type, word_order)

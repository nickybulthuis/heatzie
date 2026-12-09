import pytest

from heatzie.collector.decode import decode, encode, int_to_words, words_to_int
from heatzie.profiles.model import Register, RegType, WordOrder


def make(type: str = "s16", factor: float = 10, **kw) -> Register:
    return Register(
        id="r",
        name="r",
        address=0,
        function="input",
        type=type,
        factor=factor,
        unit=kw.pop("unit", ""),
        group="g",
        **kw,
    )


@pytest.mark.parametrize(
    ("words", "reg_type", "expected"),
    [
        ([0x0000], RegType.S16, 0),
        ([0x7FFF], RegType.S16, 32767),
        ([0xFFFF], RegType.S16, -1),
        ([0x8000], RegType.S16, -32768),
        ([0xFFFF], RegType.U16, 65535),
        ([0x00FF], RegType.U8, 255),
        ([0x00FF], RegType.S8, -1),
        ([0xAB05], RegType.U8, 5),  # only the low byte counts
        ([0xFFFE, 0xFFFF], RegType.S32, -2),
        ([0x0001, 0x0002], RegType.U32, 0x0002_0001),
    ],
)
def test_words_to_int(words, reg_type, expected):
    assert words_to_int(words, reg_type) == expected


def test_word_order():
    assert words_to_int([0x0001, 0x0002], RegType.U32, WordOrder.HIGH_FIRST) == 0x0001_0002
    assert int_to_words(0x0001_0002, RegType.U32, WordOrder.HIGH_FIRST) == [0x0001, 0x0002]


def test_wrong_word_count():
    with pytest.raises(ValueError):
        words_to_int([1], RegType.S32)


def test_negative_degree_minutes_s16_factor_10():
    # -600 DM is stored as -6000 -> 0xE890
    d = decode(make("s16", 10, unit="DM"), [0xE890])
    assert d.raw == -6000
    assert d.value == pytest.approx(-600.0)


def test_negative_degree_minutes_s32():
    reg = make("s32", 10, unit="DM")
    words = encode(reg, -123.4)
    assert words == [0xFB2E, 0xFFFF]
    assert decode(reg, words).value == pytest.approx(-123.4)


def test_missing_sensor_sentinel():
    d = decode(make("s16", 10, unit="°C"), [0x8000])
    assert d.missing and d.value is None


def test_sentinel_can_be_disabled():
    d = decode(make("s16", 10, unit="°C"), [0x8000], missing_value=None)
    assert d.value == pytest.approx(-3276.8)


def test_enum_label():
    reg = make("u8", 1, enum={10: "Uit", 20: "Warm water"})
    assert decode(reg, [20]).label == "Warm water"
    assert decode(reg, [99]).label == "onbekend (99)"


@pytest.mark.parametrize("reg_type", list(RegType))
def test_encode_decode_roundtrip(reg_type):
    reg = make(reg_type.value, 1)
    for value in (0, 1, 100, -1 if reg_type.signed else 2):
        assert decode(reg, encode(reg, value), missing_value=None).value == value


def test_encode_out_of_range():
    with pytest.raises(ValueError):
        encode(make("u8", 1), 300)

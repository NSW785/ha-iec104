"""ASDU codec tests: byte-exact vectors, round trips and robustness."""

from __future__ import annotations

import contextlib
import random
from datetime import datetime

import pytest

from iec104proto import asdu as codec
from iec104proto.asdu import (
    Asdu,
    ClockSync,
    Command,
    DoublePoint,
    EndOfInitialization,
    FloatValue,
    Interrogation,
    NormalizedValue,
    ScaledValue,
    Setpoint,
    SinglePoint,
    UnsupportedTypeError,
)
from iec104proto.asdu import (
    TestCommand as TsCommand,
)
from iec104proto.cp56 import Cp56Time
from iec104proto.errors import DecodeError
from iec104proto.types import Cot, DoublePointValue, Quality, TypeID

TIME = Cp56Time(datetime(2026, 12, 1, 13, 45, 30, 250000), day_of_week=2)
TIME_BYTES = "2a 76 2d 0d 41 0c 1a"

VECTORS: list[tuple[Asdu, str]] = [
    (
        Asdu(TypeID.M_SP_NA_1, Cot.SPONTANEOUS, 1, (SinglePoint(1001, True),)),
        "01 01 03 00 01 00 e9 03 00 01",
    ),
    (
        Asdu(
            TypeID.M_SP_NA_1,
            Cot.INTERROGATED_STATION,
            1,
            (SinglePoint(1, False, Quality.IV | Quality.NT),),
        ),
        "01 01 14 00 01 00 01 00 00 c0",
    ),
    (
        Asdu(
            TypeID.M_DP_TB_1,
            Cot.SPONTANEOUS,
            1,
            (DoublePoint(2, DoublePointValue.ON, Quality.IV, TIME),),
        ),
        f"1f 01 03 00 01 00 02 00 00 82 {TIME_BYTES}",
    ),
    (
        Asdu(
            TypeID.M_ME_NA_1,
            Cot.PERIODIC,
            1,
            (NormalizedValue(3, 0.5), NormalizedValue(4, -1.0)),
        ),
        "09 02 01 00 01 00 03 00 00 00 40 00 04 00 00 00 80 00",
    ),
    (
        Asdu(TypeID.M_ME_NB_1, Cot.SPONTANEOUS, 1, (ScaledValue(5, -5, Quality.SB),)),
        "0b 01 03 00 01 00 05 00 00 fb ff 20",
    ),
    (
        Asdu(
            TypeID.M_ME_NC_1,
            Cot.INTERROGATED_STATION,
            0x1234,
            (FloatValue(0x010203, 1.5),),
            originator=7,
        ),
        "0d 01 14 07 34 12 03 02 01 00 00 c0 3f 00",
    ),
    (
        Asdu(TypeID.M_ME_TF_1, Cot.SPONTANEOUS, 1, (FloatValue(6, -2.0, time=TIME),)),
        f"24 01 03 00 01 00 06 00 00 00 00 00 c0 00 {TIME_BYTES}",
    ),
    (
        Asdu(
            TypeID.M_ME_TD_1, Cot.SPONTANEOUS, 1, (NormalizedValue(7, 0.0, time=TIME),)
        ),
        f"22 01 03 00 01 00 07 00 00 00 00 00 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.M_ME_TE_1, Cot.SPONTANEOUS, 1, (ScaledValue(8, 256, time=TIME),)),
        f"23 01 03 00 01 00 08 00 00 00 01 00 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.M_SP_TB_1, Cot.SPONTANEOUS, 1, (SinglePoint(9, True, time=TIME),)),
        f"1e 01 03 00 01 00 09 00 00 01 {TIME_BYTES}",
    ),
    (
        Asdu(
            TypeID.M_DP_NA_1,
            Cot.SPONTANEOUS,
            1,
            (DoublePoint(10, DoublePointValue.OFF),),
        ),
        "03 01 03 00 01 00 0a 00 00 01",
    ),
    (
        Asdu(TypeID.M_EI_NA_1, Cot.INITIALIZED, 1, (EndOfInitialization(0, 0),)),
        "46 01 04 00 01 00 00 00 00 00",
    ),
    (
        Asdu(TypeID.C_IC_NA_1, Cot.ACTIVATION, 1, (Interrogation(0, 20),)),
        "64 01 06 00 01 00 00 00 00 14",
    ),
    (
        Asdu(
            TypeID.C_IC_NA_1,
            Cot.ACTIVATION_CON,
            1,
            (Interrogation(0, 21),),
            negative=True,
            test=True,
        ),
        "64 01 c7 00 01 00 00 00 00 15",
    ),
    (
        Asdu(TypeID.C_CS_NA_1, Cot.ACTIVATION, 1, (ClockSync(0, TIME),)),
        f"67 01 06 00 01 00 00 00 00 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_TS_TA_1, Cot.ACTIVATION, 1, (TsCommand(0, 0x1234, TIME),)),
        f"6b 01 06 00 01 00 00 00 00 34 12 {TIME_BYTES}",
    ),
]


@pytest.mark.parametrize(("asdu", "hex_bytes"), VECTORS)
def test_vectors(asdu: Asdu, hex_bytes: str) -> None:
    raw = bytes.fromhex(hex_bytes)
    assert asdu.encode() == raw
    assert codec.decode(raw) == asdu


def test_saturation_sets_overflow() -> None:
    raw = Asdu(
        TypeID.M_ME_NA_1, 3, 1, (NormalizedValue(1, 1.0), NormalizedValue(2, -1.5))
    ).encode()
    assert raw[6:] == bytes.fromhex("01 00 00 ff 7f 01 02 00 00 00 80 01")
    raw = Asdu(TypeID.M_ME_NB_1, 3, 1, (ScaledValue(1, 40000),)).encode()
    assert raw[-3:] == bytes.fromhex("ff 7f 01")
    raw = Asdu(TypeID.M_ME_NC_1, 3, 1, (FloatValue(1, -1e40),)).encode()
    assert raw[-5:] == bytes.fromhex("ff ff 7f ff 01")
    # Normalized NaN is not representable: 0 with OV.
    raw = Asdu(TypeID.M_ME_NA_1, 3, 1, (NormalizedValue(1, float("nan")),)).encode()
    assert raw[-3:] == bytes.fromhex("00 00 01")


def test_sequence_encoding() -> None:
    asdu = Asdu(
        TypeID.M_SP_NA_1,
        Cot.INTERROGATED_STATION,
        1,
        (SinglePoint(10, True), SinglePoint(11, False)),
        sequence=True,
    )
    raw = bytes.fromhex("01 82 14 00 01 00 0a 00 00 01 00")
    assert asdu.encode() == raw
    assert codec.decode(raw) == asdu


@pytest.mark.parametrize(
    ("asdu", "match"),
    [
        (Asdu(TypeID.M_SP_NA_1, 3, 1, ()), "objects"),
        (Asdu(TypeID.M_SP_NA_1, 64, 1, (SinglePoint(1, True),)), "COT"),
        (Asdu(TypeID.M_SP_NA_1, 3, 0x10000, (SinglePoint(1, True),)), "common"),
        (Asdu(TypeID.M_SP_NA_1, 3, 1, (SinglePoint(1, True),), 256), "originator"),
        (Asdu(TypeID.M_SP_NA_1, 3, 1, (SinglePoint(1 << 24, True),)), "IOA"),
        (
            Asdu(
                TypeID.M_SP_NA_1,
                3,
                1,
                (SinglePoint(1, True), SinglePoint(3, True)),
                sequence=True,
            ),
            "consecutive",
        ),
        (Asdu(TypeID.M_SP_NA_1, 3, 1, (FloatValue(1, 1.0),)), "needs SinglePoint"),
        (Asdu(TypeID.M_SP_TB_1, 3, 1, (SinglePoint(1, True),)), "time tag"),
        (
            Asdu(
                TypeID.M_ME_TF_1,
                3,
                1,
                tuple(FloatValue(i, 0.0, time=TIME) for i in range(1, 22)),
            ),
            "too long",
        ),
    ],
)
def test_encode_rejects(asdu: Asdu, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        asdu.encode()


@pytest.mark.parametrize(
    "hex_bytes",
    [
        "01 01 03 00 01",  # header too short
        "01 00 03 00 01 00",  # zero objects
        "01 01 03 00 01 00 01 00",  # truncated object
        "01 01 03 00 01 00 01 00 00 01 00",  # trailing octet
        "1e 01 03 00 01 00 01 00 00 01 00 00 00 00 00 01 00",  # day 0 in time tag
    ],
)
def test_decode_rejects(hex_bytes: str) -> None:
    with pytest.raises(DecodeError):
        codec.decode(bytes.fromhex(hex_bytes))


def test_decode_unsupported_type() -> None:
    with pytest.raises(UnsupportedTypeError):
        codec.decode(bytes.fromhex("25 01 06 00 01 00 01 00 00 01"))  # M_IT_TB_1


def test_header_and_mirror() -> None:
    raw = bytes.fromhex("2d 01 86 05 01 00 01 00 00 01")  # T=1, originator 5
    header = codec.decode_header(raw)
    assert (header.type_id, header.cot, header.test, header.originator) == (
        45,
        6,
        True,
        5,
    )
    assert codec.mirror(raw, Cot.UNKNOWN_TYPE, negative=True) == bytes.fromhex(
        "2d 01 ec 05 01 00 01 00 00 01"
    )


def test_encode_many_splits_at_length_limit() -> None:
    points = [SinglePoint(i, i % 2 == 0) for i in range(1, 5001)]
    asdus = codec.encode_many(TypeID.M_SP_NA_1, Cot.INTERROGATED_STATION, 1, points)
    assert len(asdus) == 84  # (249 - 6) // 4 = 60 objects per ASDU
    assert all(len(a) <= codec.MAX_ASDU_LENGTH for a in asdus)
    decoded = [o for a in asdus for o in codec.decode(a).objects]
    assert decoded == points
    floats = [FloatValue(i, 0.0) for i in range(1, 31)]
    assert len(codec.encode_many(TypeID.M_ME_NC_1, 20, 1, floats)) == 1
    assert len(codec.encode_many(TypeID.M_ME_NC_1, 20, 1, [*floats, floats[0]])) == 2


def test_fuzz_decode_raises_only_decode_error() -> None:
    rng = random.Random(104)
    seeds = [bytes.fromhex(h) for _, h in VECTORS + COMMAND_VECTORS]
    for _ in range(20000):
        if rng.random() < 0.5:
            data = bytearray(rng.choice(seeds))
            for _ in range(rng.randint(1, 4)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            data = data[: rng.randint(0, len(data) + 1)]
        else:
            data = bytearray(rng.randbytes(rng.randint(0, 40)))
        with contextlib.suppress(DecodeError):
            codec.decode(bytes(data))


T = Cot.ACTIVATION
COMMAND_VECTORS: list[tuple[Asdu, str]] = [
    (
        Asdu(TypeID.C_SC_NA_1, T, 1, (Command(5000, 1, select=True),)),
        "2d 01 06 00 01 00 88 13 00 81",
    ),
    (
        Asdu(TypeID.C_SC_NA_1, T, 1, (Command(1, 0, qualifier=1),)),
        "2d 01 06 00 01 00 01 00 00 04",
    ),
    (Asdu(TypeID.C_DC_NA_1, T, 1, (Command(2, 2),)), "2e 01 06 00 01 00 02 00 00 02"),
    (
        Asdu(TypeID.C_RC_NA_1, T, 1, (Command(3, 1, select=True),)),
        "2f 01 06 00 01 00 03 00 00 81",
    ),
    (
        Asdu(TypeID.C_SE_NA_1, T, 1, (Setpoint(4, 0.25),)),
        "30 01 06 00 01 00 04 00 00 00 20 00",
    ),
    (
        Asdu(TypeID.C_SE_NB_1, T, 1, (Setpoint(5, -100, select=True),)),
        "31 01 06 00 01 00 05 00 00 9c ff 80",
    ),
    (
        Asdu(TypeID.C_SE_NC_1, T, 1, (Setpoint(6, 21.5),)),
        "32 01 06 00 01 00 06 00 00 00 00 ac 41 00",
    ),
    (
        Asdu(TypeID.C_SC_TA_1, T, 1, (Command(7, 1, time=TIME),)),
        f"3a 01 06 00 01 00 07 00 00 01 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_DC_TA_1, T, 1, (Command(9, 1, time=TIME),)),
        f"3b 01 06 00 01 00 09 00 00 01 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_RC_TA_1, T, 1, (Command(10, 2, time=TIME),)),
        f"3c 01 06 00 01 00 0a 00 00 02 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_SE_TA_1, T, 1, (Setpoint(11, -0.5, time=TIME),)),
        f"3d 01 06 00 01 00 0b 00 00 00 c0 00 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_SE_TB_1, T, 1, (Setpoint(12, 7, time=TIME),)),
        f"3e 01 06 00 01 00 0c 00 00 07 00 00 {TIME_BYTES}",
    ),
    (
        Asdu(TypeID.C_SE_TC_1, T, 1, (Setpoint(8, 1.0, qualifier=5, time=TIME),)),
        f"3f 01 06 00 01 00 08 00 00 00 00 80 3f 05 {TIME_BYTES}",
    ),
]


@pytest.mark.parametrize(("asdu", "hex_bytes"), COMMAND_VECTORS)
def test_command_vectors(asdu: Asdu, hex_bytes: str) -> None:
    raw = bytes.fromhex(hex_bytes)
    assert asdu.encode() == raw
    assert codec.decode(raw) == asdu


def test_sco_reserved_bit_is_ignored() -> None:
    raw = bytes.fromhex("2d 01 06 00 01 00 01 00 00 03")
    assert codec.decode(raw).objects == (Command(1, 1),)


@pytest.mark.parametrize(
    "asdu",
    [
        Asdu(TypeID.C_DC_NA_1, T, 1, (Command(1, 4),)),
        Asdu(TypeID.C_SC_NA_1, T, 1, (Command(1, 1, qualifier=32),)),
        Asdu(TypeID.C_SE_NC_1, T, 1, (Setpoint(1, 1.0, qualifier=128),)),
    ],
)
def test_command_encode_rejects(asdu: Asdu) -> None:
    with pytest.raises(ValueError, match="range"):
        asdu.encode()

"""CP56Time2a codec tests with hand-computed vectors."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from iec104proto import cp56
from iec104proto.cp56 import Cp56Time
from iec104proto.errors import DecodeError

# 2026-12-01 (Tuesday) 13:45:30.250: ms 30250 = 0x762A, min 45, hour 13,
# day 1 | dow 2 << 5 = 0x41, month 12, year 26.
VECTOR = bytes.fromhex("2a 76 2d 0d 41 0c 1a")
WALL = datetime(2026, 12, 1, 13, 45, 30, 250000)


def test_encode_decode_vector() -> None:
    t = Cp56Time(WALL, day_of_week=2)
    assert t.encode() == VECTOR
    assert cp56.decode(VECTOR) == t


def test_iv_and_su_bits() -> None:
    t = Cp56Time(WALL, invalid=True, summer_time=True, day_of_week=2)
    assert t.encode() == bytes.fromhex("2a 76 ad 8d 41 0c 1a")
    assert cp56.decode(t.encode()) == t


def test_from_datetime_utc_and_local_dst() -> None:
    moment = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)  # a Wednesday
    assert Cp56Time.from_datetime(moment).encode() == bytes.fromhex(
        "00 00 00 0c 61 07 1a"
    )
    berlin = Cp56Time.from_datetime(moment, ZoneInfo("Europe/Berlin"))
    assert berlin.encode() == bytes.fromhex("00 00 00 8e 61 07 1a")  # 14:00, SU
    assert berlin.to_datetime(ZoneInfo("Europe/Berlin")) == moment


def test_midnight_and_year_edges() -> None:
    t = Cp56Time(datetime(2099, 12, 31, 23, 59, 59, 999000))
    assert cp56.decode(t.encode()) == t
    t = Cp56Time(datetime(2000, 1, 1))
    assert t.encode() == bytes.fromhex("00 00 00 00 01 01 00")


@pytest.mark.parametrize(
    "data",
    [
        bytes(6),
        bytes(8),
        bytes.fromhex("60 ea 00 00 01 01 00"),  # 60000 ms
        bytes.fromhex("00 00 3c 00 01 01 00"),  # minute 60
        bytes.fromhex("00 00 00 18 01 01 00"),  # hour 24
        bytes.fromhex("00 00 00 00 00 01 00"),  # day 0
        bytes.fromhex("00 00 00 00 1f 02 1a"),  # 31 February
        bytes.fromhex("00 00 00 00 01 0d 00"),  # month 13
        bytes.fromhex("00 00 00 00 01 01 64"),  # year 100
    ],
)
def test_decode_rejects(data: bytes) -> None:
    with pytest.raises(DecodeError):
        cp56.decode(data)


def test_unrepresentable_values() -> None:
    with pytest.raises(ValueError, match="naive"):
        Cp56Time(datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="year"):
        Cp56Time(datetime(1999, 1, 1))
    with pytest.raises(ValueError, match="day_of_week"):
        Cp56Time(datetime(2026, 1, 1), day_of_week=8)

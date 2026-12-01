"""CP56Time2a seven-octet binary time (IEC 60870-5-101 clause 7.2.6.18).

Layout (bit 0 = least significant)::

    octet 1-2  milliseconds 0..59999 (little endian, includes seconds)
    octet 3    bits 0-5 minutes, bit 7 IV (invalid)
    octet 4    bits 0-4 hours, bit 7 SU (summer time)
    octet 5    bits 0-4 day of month, bits 5-7 day of week (1 = Monday, 0 = unused)
    octet 6    bits 0-3 month
    octet 7    bits 0-6 year 0..99
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Final

from .errors import DecodeError

LENGTH: Final = 7
# VERIFY: the two-digit year is interpreted as 2000-2099 (no century in CP56).
CENTURY: Final = 2000


@dataclass(frozen=True, slots=True)
class Cp56Time:
    """A decoded CP56Time2a; ``wall`` is the naive wall-clock time it carries."""

    wall: datetime
    invalid: bool = False
    summer_time: bool = False
    day_of_week: int = 0

    def __post_init__(self) -> None:
        """Check the representable range."""
        if self.wall.tzinfo is not None:
            raise ValueError("wall time must be naive")
        if not CENTURY <= self.wall.year < CENTURY + 100:
            raise ValueError(f"year {self.wall.year} not representable")
        if not 0 <= self.day_of_week <= 7:
            raise ValueError("day_of_week must be 0..7")

    @classmethod
    def from_datetime(cls, moment: datetime, tz: tzinfo = UTC) -> Cp56Time:
        """Convert an aware datetime to wall time in ``tz``; SU follows its DST."""
        local = moment.astimezone(tz)
        return cls(
            wall=local.replace(tzinfo=None),
            summer_time=bool(local.dst()),
            day_of_week=local.isoweekday(),
        )

    def to_datetime(self, tz: tzinfo = UTC) -> datetime:
        """Interpret the wall time in ``tz`` and return an aware datetime."""
        # shortcut: ambiguous wall times at the DST fold ignore the SU bit.
        return self.wall.replace(tzinfo=tz)

    def encode(self) -> bytes:
        """Return the seven octets."""
        w = self.wall
        ms = w.second * 1000 + w.microsecond // 1000
        return bytes(
            (
                ms & 0xFF,
                ms >> 8,
                w.minute | (0x80 if self.invalid else 0),
                w.hour | (0x80 if self.summer_time else 0),
                w.day | (self.day_of_week << 5),
                w.month,
                w.year - CENTURY,
            )
        )


def decode(data: bytes) -> Cp56Time:
    """Decode seven octets.

    Raises:
        DecodeError: on a wrong length or a field out of range.

    """
    if len(data) != LENGTH:
        raise DecodeError(f"CP56Time2a needs {LENGTH} octets, got {len(data)}")
    ms = data[0] | (data[1] << 8)
    minute = data[2] & 0x3F
    hour = data[3] & 0x1F
    day = data[4] & 0x1F
    month = data[5] & 0x0F
    year = data[6] & 0x7F
    if ms > 59999 or minute > 59 or hour > 23 or year > 99:
        raise DecodeError(f"CP56Time2a time out of range: {data.hex()}")
    try:
        wall = datetime(
            CENTURY + year, month, day, hour, minute, ms // 1000, (ms % 1000) * 1000
        )
    except ValueError as err:
        raise DecodeError(f"CP56Time2a date invalid: {data.hex()} ({err})") from None
    return Cp56Time(
        wall=wall,
        invalid=bool(data[2] & 0x80),
        summer_time=bool(data[3] & 0x80),
        day_of_week=data[4] >> 5,
    )

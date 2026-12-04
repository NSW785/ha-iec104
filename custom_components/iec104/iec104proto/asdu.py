"""ASDU encoding and decoding (IEC 60870-5-101 clause 7, -104 clause 7).

ASDU layout in IEC 60870-5-104::

    octet 1    type identification
    octet 2    variable structure qualifier: bit 7 SQ, bits 0-6 number of objects
    octet 3    cause of transmission: bits 0-5 cause, bit 6 P/N, bit 7 T (test)
    octet 4    originator address
    octet 5-6  common address (little endian)
    then       information objects: IOA (3 octets, little endian) + element.
               With SQ = 1 only the first object carries an IOA; the
               following ones have IOA + 1, + 2, ...

The codec is table-driven (:data:`_CODECS`); adding a type ID means adding
an element class and one table row.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, Final

from . import cp56
from .cp56 import Cp56Time
from .errors import DecodeError
from .types import (
    COMMAND_TIME_TAGGED,
    GOOD,
    TIME_TAGGED,
    DoublePointValue,
    Quality,
    TypeID,
)

HEADER_LENGTH: Final = 6
IOA_LENGTH: Final = 3
MAX_ASDU_LENGTH: Final = 249
MAX_OBJECTS: Final = 127
MAX_IOA: Final = 0xFFFFFF
_SIQ_MASK: Final = 0xF0  # quality bits in SIQ/DIQ (bit 0 is SPI, not OV)
_FLOAT32_MAX: Final = 3.4028234663852886e38


class UnsupportedTypeError(DecodeError):
    """The type identification is not supported by this implementation."""


# --------------------------------------------------------- information objects


@dataclass(frozen=True, slots=True)
class SinglePoint:
    """M_SP_NA_1 / M_SP_TB_1."""

    ioa: int
    value: bool
    quality: Quality = GOOD
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class DoublePoint:
    """M_DP_NA_1 / M_DP_TB_1."""

    ioa: int
    value: DoublePointValue
    quality: Quality = GOOD
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class NormalizedValue:
    """M_ME_NA_1 / M_ME_TD_1; ``value`` in -1 .. 1 - 2**-15."""

    ioa: int
    value: float
    quality: Quality = GOOD
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class ScaledValue:
    """M_ME_NB_1 / M_ME_TE_1; ``value`` in -32768 .. 32767."""

    ioa: int
    value: int
    quality: Quality = GOOD
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class FloatValue:
    """M_ME_NC_1 / M_ME_TF_1 (IEEE 754 short floating point)."""

    ioa: int
    value: float
    quality: Quality = GOOD
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class Command:
    """C_SC/C_DC/C_RC (NA and TA).

    ``value`` is SCS (0/1), DCS or RCS (1 = OFF/LOWER, 2 = ON/HIGHER);
    ``select`` is the S/E bit, ``qualifier`` QU (0..31).
    """

    ioa: int
    value: int
    select: bool = False
    qualifier: int = 0
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class Setpoint:
    """C_SE_NA/NB/NC (and TA/TB/TC); ``qualifier`` is QL (0..127)."""

    ioa: int
    value: float
    select: bool = False
    qualifier: int = 0
    time: Cp56Time | None = None


@dataclass(frozen=True, slots=True)
class EndOfInitialization:
    """M_EI_NA_1; COI = ``cause`` (bits 0-6) + ``local_change`` (bit 7)."""

    ioa: int = 0
    cause: int = 0
    local_change: bool = False


@dataclass(frozen=True, slots=True)
class Interrogation:
    """C_IC_NA_1 with qualifier of interrogation QOI."""

    ioa: int = 0
    qoi: int = 20


@dataclass(frozen=True, slots=True)
class ClockSync:
    """C_CS_NA_1."""

    ioa: int
    time: Cp56Time


@dataclass(frozen=True, slots=True)
class TestCommand:
    """C_TS_TA_1 with test sequence counter TSC."""

    ioa: int
    counter: int
    time: Cp56Time


type MeasuredObject = (
    SinglePoint | DoublePoint | NormalizedValue | ScaledValue | FloatValue
)
type InfoObject = (
    MeasuredObject
    | Command
    | Setpoint
    | EndOfInitialization
    | Interrogation
    | ClockSync
    | TestCommand
)


# ------------------------------------------------------------- element codecs


def _qds(quality: Quality, overflow: bool) -> int:
    return int(quality | Quality.OV) if overflow else int(quality)


def normalized_to_raw(value: float) -> tuple[int, bool]:
    """Return the 16-bit raw value and whether it saturated.

    VERIFY: range -1 .. 1 - 2**-15, saturate and set OV (DECISIONS.md V-7).
    """
    raw = round(value * 32768) if math.isfinite(value) else 0
    clamped = max(-32768, min(32767, raw))
    return clamped, clamped != raw or not math.isfinite(value)


def _scaled_to_raw(value: int) -> tuple[int, bool]:
    clamped = max(-32768, min(32767, value))
    return clamped, clamped != value


def _enc_sp(o: Any) -> bytes:
    return bytes((int(o.value) | (o.quality & _SIQ_MASK),))


def _dec_sp(b: bytes, ioa: int) -> SinglePoint:
    return SinglePoint(ioa, bool(b[0] & 0x01), Quality(b[0] & _SIQ_MASK))


def _enc_dp(o: Any) -> bytes:
    return bytes((int(o.value) | (o.quality & _SIQ_MASK),))


def _dec_dp(b: bytes, ioa: int) -> DoublePoint:
    return DoublePoint(ioa, DoublePointValue(b[0] & 0x03), Quality(b[0] & _SIQ_MASK))


def _enc_nva(o: Any) -> bytes:
    raw, overflow = normalized_to_raw(o.value)
    return struct.pack("<hB", raw, _qds(o.quality, overflow))


def _dec_nva(b: bytes, ioa: int) -> NormalizedValue:
    raw, qds = struct.unpack_from("<hB", b)
    return NormalizedValue(ioa, raw / 32768, Quality(qds))


def _enc_sva(o: Any) -> bytes:
    raw, overflow = _scaled_to_raw(o.value)
    return struct.pack("<hB", raw, _qds(o.quality, overflow))


def _dec_sva(b: bytes, ioa: int) -> ScaledValue:
    raw, qds = struct.unpack_from("<hB", b)
    return ScaledValue(ioa, raw, Quality(qds))


def _enc_float(o: Any) -> bytes:
    value = float(o.value)
    overflow = math.isfinite(value) and abs(value) > _FLOAT32_MAX
    if overflow:
        value = math.copysign(_FLOAT32_MAX, value)
    return struct.pack("<fB", value, _qds(o.quality, overflow))


def _dec_float(b: bytes, ioa: int) -> FloatValue:
    value, qds = struct.unpack_from("<fB", b)
    return FloatValue(ioa, value, Quality(qds))


def _enc_co(o: Any) -> bytes:
    if not 0 <= o.value <= 3 or not 0 <= o.qualifier <= 31:
        raise ValueError(f"command value or qualifier out of range: {o!r}")
    return bytes((o.value | o.qualifier << 2 | (0x80 if o.select else 0),))


def _dec_sco(b: bytes, ioa: int) -> Command:
    # Bit 1 of SCO is reserved; only bit 0 carries SCS.
    return Command(ioa, b[0] & 0x01, bool(b[0] & 0x80), (b[0] >> 2) & 0x1F)


def _dec_dco(b: bytes, ioa: int) -> Command:
    return Command(ioa, b[0] & 0x03, bool(b[0] & 0x80), (b[0] >> 2) & 0x1F)


def _qos(o: Any) -> int:
    if not 0 <= o.qualifier <= 127:
        raise ValueError(f"setpoint qualifier out of range: {o!r}")
    return int(o.qualifier | (0x80 if o.select else 0))


def _setpoint(ioa: int, value: float, qos: int) -> Setpoint:
    return Setpoint(ioa, value, bool(qos & 0x80), qos & 0x7F)


def _enc_se_nva(o: Any) -> bytes:
    return struct.pack("<hB", normalized_to_raw(o.value)[0], _qos(o))


def _dec_se_nva(b: bytes, ioa: int) -> Setpoint:
    raw, qos = struct.unpack_from("<hB", b)
    return _setpoint(ioa, raw / 32768, qos)


def _enc_se_sva(o: Any) -> bytes:
    return struct.pack("<hB", _scaled_to_raw(round(o.value))[0], _qos(o))


def _dec_se_sva(b: bytes, ioa: int) -> Setpoint:
    raw, qos = struct.unpack_from("<hB", b)
    return _setpoint(ioa, raw, qos)


def _enc_se_float(o: Any) -> bytes:
    return struct.pack("<fB", o.value, _qos(o))


def _dec_se_float(b: bytes, ioa: int) -> Setpoint:
    value, qos = struct.unpack_from("<fB", b)
    return _setpoint(ioa, value, qos)


def _enc_ei(o: Any) -> bytes:
    return bytes(((o.cause & 0x7F) | (0x80 if o.local_change else 0),))


def _dec_ei(b: bytes, ioa: int) -> EndOfInitialization:
    return EndOfInitialization(ioa, b[0] & 0x7F, bool(b[0] & 0x80))


def _enc_ic(o: Any) -> bytes:
    return bytes((o.qoi,))


def _dec_ic(b: bytes, ioa: int) -> Interrogation:
    return Interrogation(ioa, b[0])


def _enc_cs(o: Any) -> bytes:
    return bytes(o.time.encode())


def _dec_cs(b: bytes, ioa: int) -> ClockSync:
    return ClockSync(ioa, cp56.decode(b))


def _enc_ts(o: Any) -> bytes:
    return struct.pack("<H", o.counter) + bytes(o.time.encode())


def _dec_ts(b: bytes, ioa: int) -> TestCommand:
    return TestCommand(ioa, b[0] | (b[1] << 8), cp56.decode(b[2:]))


@dataclass(frozen=True, slots=True)
class _Codec:
    cls: type
    size: int  # element size without IOA, without the monitoring time tag
    encode: Callable[[Any], bytes]
    decode: Callable[[bytes, int], InfoObject]


_BASE_CODECS: dict[TypeID, _Codec] = {
    TypeID.M_SP_NA_1: _Codec(SinglePoint, 1, _enc_sp, _dec_sp),
    TypeID.M_DP_NA_1: _Codec(DoublePoint, 1, _enc_dp, _dec_dp),
    TypeID.M_ME_NA_1: _Codec(NormalizedValue, 3, _enc_nva, _dec_nva),
    TypeID.M_ME_NB_1: _Codec(ScaledValue, 3, _enc_sva, _dec_sva),
    TypeID.M_ME_NC_1: _Codec(FloatValue, 5, _enc_float, _dec_float),
    TypeID.C_SC_NA_1: _Codec(Command, 1, _enc_co, _dec_sco),
    TypeID.C_DC_NA_1: _Codec(Command, 1, _enc_co, _dec_dco),
    TypeID.C_RC_NA_1: _Codec(Command, 1, _enc_co, _dec_dco),
    TypeID.C_SE_NA_1: _Codec(Setpoint, 3, _enc_se_nva, _dec_se_nva),
    TypeID.C_SE_NB_1: _Codec(Setpoint, 3, _enc_se_sva, _dec_se_sva),
    TypeID.C_SE_NC_1: _Codec(Setpoint, 5, _enc_se_float, _dec_se_float),
    TypeID.M_EI_NA_1: _Codec(EndOfInitialization, 1, _enc_ei, _dec_ei),
    TypeID.C_IC_NA_1: _Codec(Interrogation, 1, _enc_ic, _dec_ic),
    TypeID.C_CS_NA_1: _Codec(ClockSync, cp56.LENGTH, _enc_cs, _dec_cs),
    TypeID.C_TS_TA_1: _Codec(TestCommand, 2 + cp56.LENGTH, _enc_ts, _dec_ts),
}
_CODECS: dict[TypeID, _Codec] = {
    **_BASE_CODECS,
    **{
        timed: _BASE_CODECS[base]
        for base, timed in (TIME_TAGGED | COMMAND_TIME_TAGGED).items()
    },
}
_TIMED = frozenset(TIME_TAGGED.values()) | frozenset(COMMAND_TIME_TAGGED.values())


def object_length(type_id: TypeID) -> int:
    """Return the length of one information object including its IOA."""
    extra = cp56.LENGTH if type_id in _TIMED else 0
    return IOA_LENGTH + _CODECS[type_id].size + extra


def _encode_element(type_id: TypeID, obj: InfoObject) -> bytes:
    codec = _CODECS[type_id]
    if not isinstance(obj, codec.cls):
        raise ValueError(f"{type_id.name} needs {codec.cls.__name__}, got {obj!r}")
    data = codec.encode(obj)
    if type_id in _TIMED:
        time = getattr(obj, "time", None)
        if time is None:
            raise ValueError(f"{type_id.name} needs a time tag")
        data += time.encode()
    return data


def _decode_element(type_id: TypeID, body: bytes, ioa: int) -> InfoObject:
    codec = _CODECS[type_id]
    if type_id in _TIMED:
        obj = codec.decode(body[: codec.size], ioa)
        return replace(obj, time=cp56.decode(body[codec.size :]))  # type: ignore[arg-type]
    return codec.decode(body, ioa)


# ----------------------------------------------------------------------- ASDU


@dataclass(frozen=True, slots=True)
class AsduHeader:
    """The data unit identifier (first six octets)."""

    type_id: int
    sequence: bool
    count: int
    cot: int
    negative: bool
    test: bool
    originator: int
    common_address: int


@dataclass(frozen=True, slots=True)
class Asdu:
    """An ASDU with decoded information objects."""

    type_id: TypeID
    cot: int
    common_address: int
    objects: tuple[InfoObject, ...]
    originator: int = 0
    negative: bool = False
    test: bool = False
    sequence: bool = False

    def encode(self) -> bytes:
        """Return the ASDU octets.

        Raises:
            ValueError: if a field is out of range or the ASDU is too long.

        """
        if not 1 <= len(self.objects) <= MAX_OBJECTS:
            raise ValueError(f"1..{MAX_OBJECTS} objects required")
        if not 0 <= self.cot <= 0x3F:
            raise ValueError(f"COT {self.cot} out of range")
        if not 0 <= self.common_address <= 0xFFFF:
            raise ValueError(f"common address {self.common_address} out of range")
        if not 0 <= self.originator <= 0xFF:
            raise ValueError(f"originator {self.originator} out of range")
        for index, obj in enumerate(self.objects):
            if not 0 <= obj.ioa <= MAX_IOA:
                raise ValueError(f"IOA {obj.ioa} out of range")
            if self.sequence and obj.ioa != self.objects[0].ioa + index:
                raise ValueError("SQ=1 requires consecutive IOAs")
        cot = self.cot | (0x40 if self.negative else 0) | (0x80 if self.test else 0)
        out = bytearray(
            (
                self.type_id,
                len(self.objects) | (0x80 if self.sequence else 0),
                cot,
                self.originator,
            )
        )
        out += self.common_address.to_bytes(2, "little")
        for index, obj in enumerate(self.objects):
            if index == 0 or not self.sequence:
                out += obj.ioa.to_bytes(IOA_LENGTH, "little")
            out += _encode_element(self.type_id, obj)
        if len(out) > MAX_ASDU_LENGTH:
            raise ValueError(f"ASDU too long: {len(out)} > {MAX_ASDU_LENGTH}")
        return bytes(out)


def decode_header(raw: bytes) -> AsduHeader:
    """Decode the data unit identifier.

    Raises:
        DecodeError: if fewer than six octets are present or the count is 0.

    """
    if len(raw) < HEADER_LENGTH:
        raise DecodeError(f"ASDU too short: {len(raw)} octets")
    count = raw[1] & 0x7F
    if count == 0:
        raise DecodeError("ASDU with zero information objects")
    return AsduHeader(
        type_id=raw[0],
        sequence=bool(raw[1] & 0x80),
        count=count,
        cot=raw[2] & 0x3F,
        negative=bool(raw[2] & 0x40),
        test=bool(raw[2] & 0x80),
        originator=raw[3],
        common_address=raw[4] | (raw[5] << 8),
    )


def decode(raw: bytes) -> Asdu:
    """Decode a complete ASDU.

    Raises:
        UnsupportedTypeError: if the type identification is not supported.
        DecodeError: if the ASDU is malformed.

    """
    header = decode_header(raw)
    try:
        type_id = TypeID(header.type_id)
    except ValueError:
        raise UnsupportedTypeError(f"unsupported type ID {header.type_id}") from None
    element = object_length(type_id) - IOA_LENGTH
    n = header.count
    expected = HEADER_LENGTH + (
        IOA_LENGTH + n * element if header.sequence else n * (IOA_LENGTH + element)
    )
    if len(raw) != expected:
        raise DecodeError(
            f"{type_id.name}: expected {expected} octets for {n} objects, "
            f"got {len(raw)}"
        )
    objects: list[InfoObject] = []
    pos = HEADER_LENGTH
    ioa = 0
    for index in range(n):
        if index == 0 or not header.sequence:
            ioa = int.from_bytes(raw[pos : pos + IOA_LENGTH], "little")
            pos += IOA_LENGTH
        else:
            ioa += 1
        objects.append(_decode_element(type_id, raw[pos : pos + element], ioa))
        pos += element
    return Asdu(
        type_id=type_id,
        cot=header.cot,
        common_address=header.common_address,
        objects=tuple(objects),
        originator=header.originator,
        negative=header.negative,
        test=header.test,
        sequence=header.sequence,
    )


def mirror(raw: bytes, cot: int, *, negative: bool) -> bytes:
    """Return ``raw`` with a new cause and P/N bit; T and the rest are kept.

    Used to answer ASDUs the station cannot decode (e.g. COT 44).
    """
    header = bytes(raw[:2]) + bytes(
        ((raw[2] & 0x80) | (0x40 if negative else 0) | (cot & 0x3F),)
    )
    return header + bytes(raw[3:])


def encode_many(
    type_id: TypeID,
    cot: int,
    common_address: int,
    objects: Iterable[InfoObject],
    originator: int = 0,
) -> list[bytes]:
    """Encode objects into as few SQ=0 ASDUs as fit into the length limit."""
    per_asdu = min(
        MAX_OBJECTS, (MAX_ASDU_LENGTH - HEADER_LENGTH) // object_length(type_id)
    )
    items = list(objects)
    return [
        Asdu(
            type_id,
            cot,
            common_address,
            tuple(items[start : start + per_asdu]),
            originator,
        ).encode()
        for start in range(0, len(items), per_asdu)
    ]

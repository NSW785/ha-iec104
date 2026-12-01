"""APCI frame encoding and decoding (IEC 60870-5-104, clause 5).

An APDU consists of the start byte ``0x68``, a length octet (number of
octets that follow, 4 … 253), four control octets and, for I-format frames
only, an ASDU of 1 … 249 octets.

Control field layouts (bit 0 = least significant bit)::

    I-format  octet 1: N(S) bits 0-6 in bits 1-7, bit 0 = 0
              octet 2: N(S) bits 7-14
              octet 3: N(R) bits 0-6 in bits 1-7, bit 0 = 0
              octet 4: N(R) bits 7-14
    S-format  octet 1: 0x01, octet 2: 0x00, octets 3/4: N(R) as above
    U-format  octet 1: exactly one function bit (2-7) set, bits 0/1 = 1
              octets 2-4: 0x00
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Final

from .errors import DecodeError

START_BYTE: Final = 0x68
CONTROL_FIELD_LENGTH: Final = 4
MIN_LENGTH: Final = CONTROL_FIELD_LENGTH
MAX_LENGTH: Final = 253
MAX_ASDU_LENGTH: Final = MAX_LENGTH - CONTROL_FIELD_LENGTH
HEADER_LENGTH: Final = 2  # start byte + length octet
SEQ_MODULO: Final = 1 << 15


class UFunction(enum.IntEnum):
    """U-format functions; the value is the complete first control octet."""

    STARTDT_ACT = 0x07
    STARTDT_CON = 0x0B
    STOPDT_ACT = 0x13
    STOPDT_CON = 0x23
    TESTFR_ACT = 0x43
    TESTFR_CON = 0x83


def _check_seq(name: str, value: int) -> None:
    if not 0 <= value < SEQ_MODULO:
        raise ValueError(f"{name} must be in 0..{SEQ_MODULO - 1}, got {value}")


@dataclass(frozen=True, slots=True)
class IFrame:
    """Information transfer format: numbered frame carrying an ASDU."""

    send_seq: int
    recv_seq: int
    asdu: bytes

    def __post_init__(self) -> None:
        """Validate sequence numbers and ASDU length."""
        _check_seq("send_seq", self.send_seq)
        _check_seq("recv_seq", self.recv_seq)
        if not 1 <= len(self.asdu) <= MAX_ASDU_LENGTH:
            raise ValueError(
                f"ASDU length must be 1..{MAX_ASDU_LENGTH}, got {len(self.asdu)}"
            )


@dataclass(frozen=True, slots=True)
class SFrame:
    """Numbered supervisory format: acknowledges received I-frames."""

    recv_seq: int

    def __post_init__(self) -> None:
        """Validate the sequence number."""
        _check_seq("recv_seq", self.recv_seq)


@dataclass(frozen=True, slots=True)
class UFrame:
    """Unnumbered control format: STARTDT, STOPDT, TESTFR."""

    function: UFunction


type Frame = IFrame | SFrame | UFrame


def _encode_seq(value: int) -> bytes:
    return bytes(((value << 1) & 0xFE, (value >> 7) & 0xFF))


def _decode_seq(low: int, high: int) -> int:
    return (low >> 1) | (high << 7)


def encode(frame: Frame) -> bytes:
    """Encode a frame into a complete APDU."""
    match frame:
        case IFrame(send_seq=ns, recv_seq=nr, asdu=asdu):
            control = _encode_seq(ns) + _encode_seq(nr)
            payload = control + asdu
        case SFrame(recv_seq=nr):
            payload = b"\x01\x00" + _encode_seq(nr)
        case UFrame(function=function):
            payload = bytes((function, 0, 0, 0))
    return bytes((START_BYTE, len(payload))) + payload


def decode_payload(payload: bytes) -> Frame:
    """Decode the part of an APDU after the length octet.

    Raises:
        DecodeError: if the control field or the frame length is invalid.

    """
    if len(payload) < CONTROL_FIELD_LENGTH:
        raise DecodeError(f"APDU too short: {len(payload)} octets after length")
    c1, c2, c3, c4 = payload[:CONTROL_FIELD_LENGTH]
    asdu = bytes(payload[CONTROL_FIELD_LENGTH:])

    if c1 & 0x01 == 0:
        if c3 & 0x01:
            raise DecodeError("I-frame: bit 0 of control octet 3 must be 0")
        if not asdu:
            raise DecodeError("I-frame without ASDU")
        return IFrame(_decode_seq(c1, c2), _decode_seq(c3, c4), asdu)

    if c1 & 0x03 == 0x01:
        if c1 != 0x01 or c2 != 0 or c3 & 0x01:
            raise DecodeError(f"S-frame: invalid control field {payload[:4].hex()}")
        if asdu:
            raise DecodeError("S-frame must not carry an ASDU")
        return SFrame(_decode_seq(c3, c4))

    if c2 or c3 or c4:
        raise DecodeError(f"U-frame: invalid control field {payload[:4].hex()}")
    try:
        function = UFunction(c1)
    except ValueError:
        raise DecodeError(f"U-frame: invalid function octet 0x{c1:02x}") from None
    if asdu:
        raise DecodeError("U-frame must not carry an ASDU")
    return UFrame(function)


def decode(apdu: bytes) -> Frame:
    """Decode one complete APDU (start byte, length octet and payload).

    Raises:
        DecodeError: if the bytes do not form exactly one valid APDU.

    """
    if len(apdu) < HEADER_LENGTH:
        raise DecodeError("APDU too short")
    if apdu[0] != START_BYTE:
        raise DecodeError(f"invalid start byte 0x{apdu[0]:02x}")
    length = apdu[1]
    if not MIN_LENGTH <= length <= MAX_LENGTH:
        raise DecodeError(f"invalid APDU length {length}")
    if len(apdu) != HEADER_LENGTH + length:
        raise DecodeError(
            f"APDU length octet says {length}, got {len(apdu) - HEADER_LENGTH}"
        )
    return decode_payload(apdu[HEADER_LENGTH:])


class FrameParser:
    """Incremental parser that splits a TCP byte stream into frames.

    Usage::

        parser.feed(data)
        while (frame := parser.next_frame()) is not None:
            handle(frame)

    After a :class:`DecodeError` the stream is out of sync and the connection
    must be closed; the parser does not try to resynchronise.
    """

    __slots__ = ("_buffer",)

    def __init__(self) -> None:
        """Create an empty parser."""
        self._buffer = bytearray()

    @property
    def buffered(self) -> int:
        """Return the number of buffered, not yet parsed octets."""
        return len(self._buffer)

    def feed(self, data: bytes) -> None:
        """Append received bytes."""
        self._buffer += data

    def next_frame(self) -> Frame | None:
        """Return the next complete frame, or ``None`` if more data is needed.

        Raises:
            DecodeError: on an invalid start byte, length or control field.

        """
        buffer = self._buffer
        if not buffer:
            return None
        if buffer[0] != START_BYTE:
            raise DecodeError(f"invalid start byte 0x{buffer[0]:02x}")
        if len(buffer) < HEADER_LENGTH:
            return None
        length = buffer[1]
        if not MIN_LENGTH <= length <= MAX_LENGTH:
            raise DecodeError(f"invalid APDU length {length}")
        end = HEADER_LENGTH + length
        if len(buffer) < end:
            return None
        payload = bytes(buffer[HEADER_LENGTH:end])
        del buffer[:end]
        return decode_payload(payload)

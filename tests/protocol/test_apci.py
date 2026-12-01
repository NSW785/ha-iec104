"""Byte-exact tests for APCI frame encoding and decoding."""

from __future__ import annotations

import contextlib
import random

import pytest

from iec104proto.apci import (
    MAX_ASDU_LENGTH,
    FrameParser,
    IFrame,
    SFrame,
    UFrame,
    UFunction,
    decode,
    encode,
)
from iec104proto.errors import DecodeError

# C_IC_NA_1, VSQ=1, COT=6 (act), OA=0, CA=1, IOA=0, QOI=20 (station GI)
GI_ASDU = bytes.fromhex("64 01 06 00 01 00 00 00 00 14")

VECTORS: list[tuple[str, object]] = [
    ("68 04 07 00 00 00", UFrame(UFunction.STARTDT_ACT)),
    ("68 04 0b 00 00 00", UFrame(UFunction.STARTDT_CON)),
    ("68 04 13 00 00 00", UFrame(UFunction.STOPDT_ACT)),
    ("68 04 23 00 00 00", UFrame(UFunction.STOPDT_CON)),
    ("68 04 43 00 00 00", UFrame(UFunction.TESTFR_ACT)),
    ("68 04 83 00 00 00", UFrame(UFunction.TESTFR_CON)),
    ("68 04 01 00 00 00", SFrame(0)),
    ("68 04 01 00 0a 00", SFrame(5)),
    ("68 04 01 00 00 01", SFrame(128)),
    ("68 04 01 00 fe ff", SFrame(32767)),
    ("68 0e 00 00 00 00 64 01 06 00 01 00 00 00 00 14", IFrame(0, 0, GI_ASDU)),
    ("68 0e 02 00 04 00 64 01 06 00 01 00 00 00 00 14", IFrame(1, 2, GI_ASDU)),
    # N(S)=200: low = (200 << 1) & 0xfe = 0x90, high = 200 >> 7 = 1
    ("68 0e 90 01 fe ff 64 01 06 00 01 00 00 00 00 14", IFrame(200, 32767, GI_ASDU)),
    ("68 0e fe ff 00 00 64 01 06 00 01 00 00 00 00 14", IFrame(32767, 0, GI_ASDU)),
]


@pytest.mark.parametrize(("hex_bytes", "frame"), VECTORS)
def test_encode(hex_bytes: str, frame: IFrame | SFrame | UFrame) -> None:
    assert encode(frame) == bytes.fromhex(hex_bytes)


@pytest.mark.parametrize(("hex_bytes", "frame"), VECTORS)
def test_decode(hex_bytes: str, frame: IFrame | SFrame | UFrame) -> None:
    assert decode(bytes.fromhex(hex_bytes)) == frame


def test_max_length_i_frame_roundtrip() -> None:
    frame = IFrame(1, 1, bytes(range(MAX_ASDU_LENGTH)))
    data = encode(frame)
    assert data[1] == 253
    assert len(data) == 255
    assert decode(data) == frame


@pytest.mark.parametrize(
    ("hex_bytes", "message"),
    [
        ("", "too short"),
        ("68", "too short"),
        ("67 04 07 00 00 00", "start byte"),
        ("68 03 07 00 00", "length"),
        ("68 fe" + " 00" * 254, "length"),
        ("68 04 07 00 00", "length octet says"),
        ("68 04 07 00 00 00 00", "length octet says"),
        ("68 04 00 00 00 00", "without ASDU"),
        ("68 05 00 00 01 00 64", "bit 0"),
        ("68 04 05 00 00 00", "S-frame"),
        ("68 04 01 01 00 00", "S-frame"),
        ("68 04 01 00 01 00", "S-frame"),
        ("68 05 01 00 00 00 64", "S-frame must not"),
        ("68 04 0f 00 00 00", "function"),
        ("68 04 03 00 00 00", "function"),
        ("68 04 07 01 00 00", "U-frame"),
        ("68 04 07 00 00 01", "U-frame"),
        ("68 05 07 00 00 00 64", "U-frame must not"),
    ],
)
def test_decode_rejects_invalid(hex_bytes: str, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        decode(bytes.fromhex(hex_bytes))


@pytest.mark.parametrize(
    "factory",
    [
        lambda: IFrame(-1, 0, b"\x01"),
        lambda: IFrame(0, 32768, b"\x01"),
        lambda: IFrame(0, 0, b""),
        lambda: IFrame(0, 0, bytes(MAX_ASDU_LENGTH + 1)),
        lambda: SFrame(32768),
    ],
)
def test_frame_constructor_validation(factory: object) -> None:
    with pytest.raises(ValueError, match="must be"):
        factory()  # type: ignore[operator]


def test_parser_handles_split_and_concatenated_frames() -> None:
    stream = (
        encode(UFrame(UFunction.STARTDT_ACT))
        + encode(IFrame(0, 0, GI_ASDU))
        + encode(SFrame(7))
    )
    parser = FrameParser()
    frames = []
    for byte in stream:  # worst case: one byte at a time
        parser.feed(bytes([byte]))
        while (frame := parser.next_frame()) is not None:
            frames.append(frame)
    assert frames == [UFrame(UFunction.STARTDT_ACT), IFrame(0, 0, GI_ASDU), SFrame(7)]
    assert parser.buffered == 0

    parser.feed(stream)
    assert parser.next_frame() == UFrame(UFunction.STARTDT_ACT)
    assert parser.next_frame() == IFrame(0, 0, GI_ASDU)
    assert parser.next_frame() == SFrame(7)
    assert parser.next_frame() is None


@pytest.mark.parametrize(
    "hex_bytes", ["00 68 04 07 00 00 00", "68 02 00 00", "68 ff", "68 04 0f 00 00 00"]
)
def test_parser_rejects_invalid_stream(hex_bytes: str) -> None:
    parser = FrameParser()
    parser.feed(bytes.fromhex(hex_bytes))
    with pytest.raises(DecodeError):
        parser.next_frame()


def test_parser_waits_for_length_octet() -> None:
    parser = FrameParser()
    parser.feed(b"\x68")
    assert parser.next_frame() is None


def test_fuzz_parser_raises_only_decode_error() -> None:
    """Random and mutated input never raises anything but DecodeError."""
    rng = random.Random(104)
    valid = [bytes.fromhex(h) for h, _ in VECTORS]
    for _ in range(20_000):
        if rng.random() < 0.5:
            data = bytearray(rng.choice(valid))
            for _ in range(rng.randint(1, 3)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            if rng.random() < 0.3:
                del data[rng.randrange(len(data)) :]
        else:
            data = bytearray(rng.randrange(256) for _ in range(rng.randint(0, 300)))
        parser = FrameParser()
        parser.feed(bytes(data))
        with contextlib.suppress(DecodeError):
            while parser.next_frame() is not None:
                pass
        with contextlib.suppress(DecodeError):
            decode(bytes(data))

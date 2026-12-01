"""Minimal IEC 60870-5-104 controlling station (SCADA) for tests.

It speaks raw APCI so tests can check exact bytes and provoke protocol
errors. It intentionally implements only what tests need.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import TracebackType
from typing import Self

from iec104proto.apci import (
    FrameParser,
    IFrame,
    SFrame,
    UFrame,
    UFunction,
    encode,
)

type Frame = IFrame | SFrame | UFrame

TIMEOUT = 5.0


class MockScada:
    """Test client with explicit control over every frame."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.vs = 0
        self.vr = 0
        self._parser = FrameParser()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port)

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await self._writer.wait_closed()
            self._writer = None

    def send_raw(self, data: bytes) -> None:
        assert self._writer is not None
        self._writer.write(data)

    def send(self, frame: Frame) -> None:
        self.send_raw(encode(frame))

    def send_u(self, function: UFunction) -> None:
        self.send(UFrame(function))

    def send_asdu(self, asdu: bytes) -> None:
        self.send(IFrame(self.vs, self.vr, asdu))
        self.vs = (self.vs + 1) % 32768

    def ack(self) -> None:
        self.send(SFrame(self.vr))

    async def receive(self, timeout: float = TIMEOUT) -> Frame:
        """Return the next frame; I-frames advance V(R)."""
        assert self._reader is not None
        async with asyncio.timeout(timeout):
            while (frame := self._parser.next_frame()) is None:
                data = await self._reader.read(4096)
                if not data:
                    raise ConnectionError("connection closed by server")
                self._parser.feed(data)
        if isinstance(frame, IFrame):
            self.vr = (frame.send_seq + 1) % 32768
        return frame

    async def expect(self, expected: Frame, timeout: float = TIMEOUT) -> None:
        frame = await self.receive(timeout)
        assert frame == expected, f"expected {expected}, got {frame}"

    async def start_dt(self) -> None:
        self.send_u(UFunction.STARTDT_ACT)
        await self.expect(UFrame(UFunction.STARTDT_CON))

    async def wait_closed(self, timeout: float = TIMEOUT) -> None:
        """Wait until the server closes the connection."""
        assert self._reader is not None
        async with asyncio.timeout(timeout):
            with contextlib.suppress(ConnectionError):
                while await self._reader.read(4096):
                    pass

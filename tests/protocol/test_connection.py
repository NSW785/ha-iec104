"""Connection driver edge cases with a fake transport."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import pytest

from iec104proto.apci import UFrame, UFunction, encode
from iec104proto.connection import Connection
from iec104proto.session import ApciParameters
from iec104proto.transport import StreamTransport


@dataclass(eq=False)
class FakeTransport:
    incoming: asyncio.Queue[bytes] = field(default_factory=asyncio.Queue)
    written: bytearray = field(default_factory=bytearray)
    closed: bool = False
    error: OSError | None = None

    @property
    def peer(self) -> tuple[str, int]:
        return ("192.0.2.1", 50000)

    async def read(self, max_bytes: int) -> bytes:
        if self.error is not None:
            raise self.error
        return await self.incoming.get()

    def write(self, data: bytes) -> None:
        self.written += data

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


@dataclass
class Handler:
    closed: list[str] = field(default_factory=list)
    fail_on_close: bool = False

    def data_transfer_started(self, conn: Connection) -> None:
        return None

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        return None

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        return None

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        self.closed.append(str(conn.close_reason))
        if self.fail_on_close:
            raise RuntimeError("handler broke")


async def test_cancelled_connection_is_closed_and_reported() -> None:
    transport, handler = FakeTransport(), Handler()
    conn = Connection(transport, ApciParameters(), handler)
    task = asyncio.create_task(conn.run())
    transport.incoming.put_nowait(encode(UFrame(UFunction.STARTDT_ACT)))
    for _ in range(3):
        await asyncio.sleep(0)
    assert conn.is_started
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conn.closed
    assert transport.closed
    assert handler.closed == ["connection task cancelled"]
    # A second finish does nothing.
    await conn._finish()
    assert handler.closed == ["connection task cancelled"]


async def test_handler_error_on_close_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport, handler = FakeTransport(), Handler(fail_on_close=True)
    conn = Connection(transport, ApciParameters(), handler)
    conn.close("closed before running")  # no timer is scheduled afterwards
    with caplog.at_level(logging.ERROR):
        await conn.run()
    assert handler.closed == ["closed before running"]
    assert "Handler failed on close" in caplog.text


async def test_stream_transport_without_peer_address() -> None:
    class Writer:
        def get_extra_info(self, name: str) -> None:
            return None

    transport = StreamTransport(
        asyncio.StreamReader(),
        Writer(),  # type: ignore[arg-type]
    )
    assert transport.peer == ("unknown", 0)


async def test_transport_error_closes_the_connection() -> None:
    transport = FakeTransport(error=ConnectionResetError("reset by peer"))
    handler = Handler()
    await Connection(transport, ApciParameters(), handler).run()
    assert handler.closed == ["transport error: reset by peer"]

"""Transport abstraction between the APCI layer and the network.

The protocol layer only depends on the :class:`Transport` protocol. The TCP
implementation wraps asyncio streams; TLS (IEC 62351-3) can be added later
by passing an ``ssl.SSLContext`` to the server, without changing the
protocol layer (DECISIONS.md, ADR-005).
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Protocol


class Transport(Protocol):
    """Byte stream transport used by a connection."""

    @property
    def peer(self) -> tuple[str, int]:
        """Return the remote host and port."""

    async def read(self, max_bytes: int) -> bytes:
        """Read up to ``max_bytes``; return ``b""`` at end of stream."""

    def write(self, data: bytes) -> None:
        """Queue bytes for sending (non-blocking)."""

    def close(self) -> None:
        """Close the transport."""

    async def wait_closed(self) -> None:
        """Wait until the transport is closed."""


class StreamTransport:
    """:class:`Transport` on top of an asyncio ``StreamReader``/``StreamWriter``."""

    __slots__ = ("_peer", "_reader", "_writer")

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """Wrap an accepted stream pair."""
        self._reader = reader
        self._writer = writer
        peername = writer.get_extra_info("peername")
        if isinstance(peername, tuple) and len(peername) >= 2:
            self._peer = (str(peername[0]), int(peername[1]))
        else:
            self._peer = ("unknown", 0)

    @property
    def peer(self) -> tuple[str, int]:
        """Return the remote host and port."""
        return self._peer

    async def read(self, max_bytes: int) -> bytes:
        """Read up to ``max_bytes``; return ``b""`` at end of stream."""
        return await self._reader.read(max_bytes)

    def write(self, data: bytes) -> None:
        """Queue bytes for sending unless the transport is closing."""
        if data and not self._writer.is_closing():
            self._writer.write(data)

    def close(self) -> None:
        """Close the transport."""
        self._writer.close()

    async def wait_closed(self) -> None:
        """Wait until the transport is closed, ignoring connection errors."""
        with contextlib.suppress(ConnectionError, OSError):
            await self._writer.wait_closed()

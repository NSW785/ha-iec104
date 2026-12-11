"""Asyncio driver that runs an :class:`ApciSession` over a :class:`Transport`."""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, assert_never

from .session import (
    ApciParameters,
    ApciSession,
    AsduReceived,
    DataTransferStarted,
    DataTransferState,
    DataTransferStopped,
    SessionCounters,
)
from .transport import Transport

_LOGGER = logging.getLogger(__name__)

READ_CHUNK = 4096


class ConnectionHandler(Protocol):
    """Callbacks from a connection. They run in the event loop and must not block."""

    def data_transfer_started(self, conn: Connection) -> None:
        """Handle STARTDT confirmed on ``conn``."""

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        """Handle data transfer stopped; ``unsent`` were queued, never sent."""

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        """Handle an ASDU received in an I-frame."""

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        """Handle a closed connection; ``pending`` were not acknowledged."""


class Connection:
    """One IEC 60870-5-104 connection in the controlled-station role."""

    def __init__(
        self,
        transport: Transport,
        params: ApciParameters,
        handler: ConnectionHandler,
        *,
        group: str = "default",
    ) -> None:
        """Create a connection; call :meth:`run` to process it."""
        self._transport = transport
        self._handler = handler
        self._loop = asyncio.get_running_loop()
        self._session = ApciSession(params, self._loop.time())
        self._timer: asyncio.TimerHandle | None = None
        self._finished = False
        self.group = group

    def __repr__(self) -> str:
        """Return a short description for logs."""
        host, port = self.peer
        return f"<Connection {host}:{port} {self.state.value}>"

    @property
    def peer(self) -> tuple[str, int]:
        """Return the remote host and port."""
        return self._transport.peer

    @property
    def state(self) -> DataTransferState:
        """Return the data transfer state."""
        return self._session.state

    @property
    def is_started(self) -> bool:
        """Return True if ASDUs can be sent."""
        return self._session.is_started

    @property
    def closed(self) -> bool:
        """Return True once the connection is closed."""
        return self._session.closed

    @property
    def close_reason(self) -> str | None:
        """Return why the connection was closed."""
        return self._session.close_reason

    @property
    def counters(self) -> SessionCounters:
        """Return the frame counters."""
        return self._session.counters

    async def run(self) -> None:
        """Process the connection until it is closed."""
        self._reschedule()
        try:
            while not self._session.closed:
                data = await self._transport.read(READ_CHUNK)
                if not data:
                    self._session.close("connection closed by peer")
                    break
                self._session.receive(data, self._loop.time())
                self._process()
        except (ConnectionError, OSError) as err:
            self._session.close(f"transport error: {err}")
        except asyncio.CancelledError:
            self._session.close("connection task cancelled")
            raise
        finally:
            await self._finish()

    def send_asdu(self, asdu: bytes) -> None:
        """Send an ASDU (queued while the k window is full).

        Raises:
            NotStartedError: if data transfer is not started.
            ConnectionClosedError: if the connection is closed.

        """
        self._session.send_asdu(asdu, self._loop.time())
        self._process()

    def force_stop(self) -> None:
        """Stop data transfer without STOPDT (redundancy switch-over)."""
        self._session.force_stop()
        self._process()

    def close(self, reason: str) -> None:
        """Close the connection."""
        self._session.close(reason)
        self._process()

    def _on_timer(self) -> None:
        self._timer = None
        self._session.tick(self._loop.time())
        self._process()

    def _reschedule(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        deadline = self._session.next_deadline()
        if deadline is not None:
            self._timer = self._loop.call_at(deadline, self._on_timer)

    def _process(self) -> None:
        """Flush output, dispatch events and react to closing."""
        session = self._session
        self._transport.write(session.data_to_send())
        for event in session.pop_events():
            try:
                match event:
                    case AsduReceived(asdu=asdu):
                        self._handler.asdu_received(self, asdu)
                    case DataTransferStarted():
                        self._handler.data_transfer_started(self)
                    case DataTransferStopped(unsent=unsent):
                        self._handler.data_transfer_stopped(self, list(unsent))
                    case _:  # pragma: no cover - the event types are exhaustive
                        assert_never(event)
            except Exception:
                _LOGGER.exception("Handler failed for %s on %r", event, self)
            # A handler may have sent data.
            self._transport.write(session.data_to_send())
        if session.closed:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._transport.close()
        else:
            self._reschedule()

    async def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._process()
        await self._transport.wait_closed()
        _LOGGER.debug("%r closed: %s", self, self._session.close_reason)
        try:
            self._handler.connection_closed(self, self._session.pending_asdus())
        except Exception:
            _LOGGER.exception("Handler failed on close of %r", self)

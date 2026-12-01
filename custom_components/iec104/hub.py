"""Glue between Home Assistant and the protocol server."""

from __future__ import annotations

import logging
from typing import Any

from .iec104proto.connection import Connection
from .iec104proto.server import Iec104Server, ServerConfig

_LOGGER = logging.getLogger(__name__)


class Iec104Hub:
    """Owns the IEC 104 server of one config entry.

    Milestone M2: the server accepts connections and runs the APCI
    procedures; received ASDUs are only logged. The station logic follows
    in M3/M4.
    """

    def __init__(self, port: int, common_address: int, host: str | None = None) -> None:
        """Create the hub; call :meth:`async_start`.

        ``host`` is the bind address; None listens on all interfaces.
        """
        self.common_address = common_address
        self.server = Iec104Server(ServerConfig(port=port, host=host), self)

    async def async_start(self) -> None:
        """Start the server. Raises OSError if the port cannot be bound."""
        await self.server.start()

    async def async_stop(self) -> None:
        """Stop the server and close all connections."""
        await self.server.stop()

    def diagnostics(self) -> dict[str, Any]:
        """Return server state for the diagnostics platform."""
        stats = self.server.statistics
        return {
            "serving": self.server.is_serving,
            "port": self.server.port,
            "connections_accepted": stats.connections_accepted,
            "connections_rejected": stats.connections_rejected,
            "connections_closed": stats.connections_closed,
            "last_error": stats.last_error,
            "groups": {
                name: {
                    "connections": [
                        {
                            "state": conn.state.value,
                            "active": group.active is conn,
                            "counters": {
                                "rx_i": conn.counters.rx_i,
                                "tx_i": conn.counters.tx_i,
                                "rx_s": conn.counters.rx_s,
                                "tx_s": conn.counters.tx_s,
                                "rx_u": conn.counters.rx_u,
                                "tx_u": conn.counters.tx_u,
                            },
                        }
                        for conn in group.connections
                    ],
                }
                for name, group in self.server.groups.items()
            },
        }

    # ServerHandler callbacks -------------------------------------------

    def data_transfer_started(self, conn: Connection) -> None:
        """Log STARTDT."""
        _LOGGER.debug("Data transfer started on %r", conn)

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        """Log STOPDT."""
        _LOGGER.debug("Data transfer stopped on %r (%d unsent)", conn, len(unsent))

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        """Log received ASDUs (station logic follows in M3/M4)."""
        _LOGGER.debug("ASDU from %r: %s", conn, asdu.hex(" "))

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        """Log closed connections."""
        _LOGGER.debug("%r closed (%d pending)", conn, len(pending))

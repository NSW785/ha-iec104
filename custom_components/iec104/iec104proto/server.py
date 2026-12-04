"""TCP server for the controlled station.

Features: client IP whitelist, connection limit and redundancy groups.

Redundancy (IEC 60870-5-104 Ed.2): connections are assigned to a
redundancy group by client address. Within a group only one connection
transfers data at a time. When a second connection of the group sends
STARTDT act, the previously active one is stopped without a STOPDT
exchange. VERIFY: switch-over behaviour, see DECISIONS.md V-1.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import ssl
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .connection import Connection
from .session import ApciParameters
from .transport import StreamTransport

_LOGGER = logging.getLogger(__name__)

type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

DEFAULT_GROUP = "default"


def parse_networks(entries: Sequence[str]) -> tuple[IPNetwork, ...]:
    """Parse IP addresses or CIDR networks.

    Raises:
        ValueError: if an entry is not a valid address or network.

    """
    return tuple(ipaddress.ip_network(entry.strip(), strict=False) for entry in entries)


def _address_in(host: str, networks: Sequence[IPNetwork]) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in networks)


@dataclass(frozen=True, slots=True)
class RedundancyGroupConfig:
    """A redundancy group: clients whose address matches ``clients``."""

    name: str
    clients: tuple[IPNetwork, ...] = ()  # empty: every client not matched before


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """Server configuration."""

    port: int = 2404
    host: str | Sequence[str] | None = None  # None: all interfaces
    apci: ApciParameters = field(default_factory=ApciParameters)
    allowed_clients: tuple[IPNetwork, ...] = ()  # empty: allow all
    max_connections: int = 2
    redundancy_groups: tuple[RedundancyGroupConfig, ...] = ()
    ssl_context: ssl.SSLContext | None = None

    def __post_init__(self) -> None:
        """Validate the configuration."""
        if not 0 <= self.port <= 65535:
            raise ValueError(f"port must be in 0..65535, got {self.port}")
        if self.max_connections < 1:
            raise ValueError("max_connections must be at least 1")
        names = [group.name for group in self.redundancy_groups]
        if len(names) != len(set(names)):
            raise ValueError("redundancy group names must be unique")


class ServerHandler(Protocol):
    """Application callbacks. They run in the event loop and must not block."""

    def data_transfer_started(self, conn: Connection) -> None:
        """Handle a connection that became the active one of its group."""

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        """Handle a connection whose data transfer stopped."""

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        """Handle a received ASDU."""

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        """Handle a closed connection with its unacknowledged ASDUs."""


class NullHandler:
    """Handler that ignores everything."""

    def data_transfer_started(self, conn: Connection) -> None:
        """Ignore."""

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        """Ignore."""

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        """Ignore."""

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        """Ignore."""


@dataclass(slots=True)
class ServerStatistics:
    """Server-level counters for diagnostics."""

    connections_accepted: int = 0
    connections_rejected: int = 0
    connections_closed: int = 0
    i_frames_rx_closed: int = 0  # I-frames of connections that are closed
    i_frames_tx_closed: int = 0
    last_error: str | None = None
    last_error_time: float | None = None  # time.time()

    def record_error(self, message: str) -> None:
        """Remember the most recent error."""
        self.last_error = message
        self.last_error_time = time.time()


class RedundancyGroup:
    """Runtime state of a redundancy group."""

    __slots__ = ("active", "config", "connections")

    def __init__(self, config: RedundancyGroupConfig) -> None:
        """Create an empty group."""
        self.config = config
        self.connections: list[Connection] = []
        self.active: Connection | None = None

    @property
    def name(self) -> str:
        """Return the group name."""
        return self.config.name


class Iec104Server:
    """IEC 60870-5-104 server (controlled station)."""

    def __init__(
        self, config: ServerConfig, handler: ServerHandler | None = None
    ) -> None:
        """Create a server; call :meth:`start` to listen."""
        self.config = config
        self.handler: ServerHandler = handler or NullHandler()
        self.statistics = ServerStatistics()
        group_configs = config.redundancy_groups or (
            RedundancyGroupConfig(DEFAULT_GROUP),
        )
        self.groups = {gc.name: RedundancyGroup(gc) for gc in group_configs}
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def connections(self) -> list[Connection]:
        """Return all open connections."""
        return [c for g in self.groups.values() for c in g.connections]

    @property
    def is_serving(self) -> bool:
        """Return True while the server listens."""
        return self._server is not None and self._server.is_serving()

    @property
    def port(self) -> int:
        """Return the bound port (useful with port 0).

        With port 0 and several bind addresses (host None binds IPv4 and
        IPv6) each socket may get a different port; this returns the first.
        """
        if self._server is None or not self._server.sockets:
            return self.config.port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        """Start listening.

        Raises:
            OSError: if the port cannot be bound.

        """
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._accept,
            host=self.config.host,
            port=self.config.port,
            ssl=self.config.ssl_context,
        )
        _LOGGER.info("IEC 104 server listening on port %s", self.port)

    async def stop(self) -> None:
        """Stop listening and close all connections."""
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for conn in self.connections:
            conn.close("server stopped")
        tasks = list(self._tasks)
        if tasks:
            _done, still_running = await asyncio.wait(tasks, timeout=5)
            for task in still_running:
                task.cancel()
            if still_running:
                await asyncio.wait(still_running)
        if server is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(server.wait_closed(), timeout=5)

    @property
    def i_frames(self) -> tuple[int, int]:
        """Return the received and sent I-frames since start (all connections)."""
        live = self.connections
        return (
            self.statistics.i_frames_rx_closed + sum(c.counters.rx_i for c in live),
            self.statistics.i_frames_tx_closed + sum(c.counters.tx_i for c in live),
        )

    @property
    def data_transfer_active(self) -> bool:
        """Return True if at least one connection has started data transfer."""
        return any(c.is_started for c in self.connections)

    def send_to_group(self, group: str, asdu: bytes) -> bool:
        """Send an ASDU on the active connection of ``group``.

        Returns False if the group has no active connection.
        """
        active = self.groups[group].active
        if active is None or not active.is_started:
            return False
        active.send_asdu(asdu)
        return True

    def group_for(self, host: str) -> RedundancyGroup | None:
        """Return the redundancy group a client address belongs to.

        Groups with explicit client networks take precedence; the first group
        without networks catches all remaining clients. Returns None if no
        group matches.
        """
        fallback: RedundancyGroup | None = None
        for group in self.groups.values():
            if not group.config.clients:
                fallback = fallback or group
            elif _address_in(host, group.config.clients):
                return group
        return fallback

    def _reject_reason(self, host: str) -> str | None:
        allowed = self.config.allowed_clients
        if allowed and not _address_in(host, allowed):
            return "client address not in whitelist"
        if len(self.connections) >= self.config.max_connections:
            return f"connection limit ({self.config.max_connections}) reached"
        if self.group_for(host) is None:
            return "client address not in any redundancy group"
        return None

    async def _accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        transport = StreamTransport(reader, writer)
        host, port = transport.peer
        if (reason := self._reject_reason(host)) is not None:
            self.statistics.connections_rejected += 1
            self.statistics.record_error(f"rejected {host}: {reason}")
            _LOGGER.warning("Rejected connection from %s:%s: %s", host, port, reason)
            transport.close()
            await transport.wait_closed()
            return

        group = self.group_for(host)
        assert group is not None  # checked by _reject_reason
        conn = Connection(transport, self.config.apci, _GroupHandler(self, group))
        conn.group = group.name
        group.connections.append(conn)
        self.statistics.connections_accepted += 1
        _LOGGER.info(
            "Accepted connection from %s:%s (group %s)", host, port, group.name
        )
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await conn.run()
        finally:
            if task is not None:
                self._tasks.discard(task)

    def connection_finished(self, group: RedundancyGroup, conn: Connection) -> None:
        """Remove a closed connection from its group (internal bookkeeping)."""
        if conn in group.connections:
            group.connections.remove(conn)
        if group.active is conn:
            group.active = None
        self.statistics.connections_closed += 1
        self.statistics.i_frames_rx_closed += conn.counters.rx_i
        self.statistics.i_frames_tx_closed += conn.counters.tx_i
        reason = conn.close_reason or "closed"
        if reason not in ("connection closed by peer", "server stopped"):
            self.statistics.record_error(f"{conn.peer[0]}: {reason}")
        _LOGGER.info("Connection from %s:%s closed: %s", *conn.peer, reason)


class _GroupHandler:
    """Connection handler that applies redundancy rules, then forwards."""

    __slots__ = ("_group", "_server")

    def __init__(self, server: Iec104Server, group: RedundancyGroup) -> None:
        self._server = server
        self._group = group

    def data_transfer_started(self, conn: Connection) -> None:
        previous = self._group.active
        self._group.active = conn
        if previous is not None and previous is not conn and not previous.closed:
            _LOGGER.info("Redundancy group %s: switching to %r", self._group.name, conn)
            previous.force_stop()
        self._server.handler.data_transfer_started(conn)

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        if self._group.active is conn:
            self._group.active = None
        self._server.handler.data_transfer_stopped(conn, unsent)

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        self._server.handler.asdu_received(conn, asdu)

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        self._server.connection_finished(self._group, conn)
        self._server.handler.connection_closed(conn, pending)

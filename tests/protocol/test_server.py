"""Server tests over real localhost TCP connections with a mock SCADA client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from iec104proto.apci import IFrame, SFrame, UFrame, UFunction
from iec104proto.connection import Connection
from iec104proto.server import (
    Iec104Server,
    RedundancyGroupConfig,
    ServerConfig,
    parse_networks,
)
from iec104proto.session import ApciParameters, DataTransferState
from tests.mock_scada import MockScada

pytestmark = pytest.mark.usefixtures("socket_enabled")

HOST = "127.0.0.1"
ASDU = bytes.fromhex("64 01 06 00 01 00 00 00 00 14")
ASDU2 = bytes.fromhex("01 01 03 00 01 00 01 00 00 01")


@dataclass
class Recorder:
    """ServerHandler that records all callbacks."""

    events: list[tuple[str, Connection, object]] = field(default_factory=list)
    asdu_event: asyncio.Event = field(default_factory=asyncio.Event)
    closed_event: asyncio.Event = field(default_factory=asyncio.Event)
    fail: bool = False

    def data_transfer_started(self, conn: Connection) -> None:
        self.events.append(("started", conn, None))

    def data_transfer_stopped(self, conn: Connection, unsent: list[bytes]) -> None:
        self.events.append(("stopped", conn, unsent))

    def asdu_received(self, conn: Connection, asdu: bytes) -> None:
        self.events.append(("asdu", conn, asdu))
        self.asdu_event.set()
        if self.fail:
            raise RuntimeError("handler failure")

    def connection_closed(self, conn: Connection, pending: list[bytes]) -> None:
        self.events.append(("closed", conn, pending))
        self.closed_event.set()

    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.events]


type ServerFactory = Callable[..., Awaitable[tuple[Iec104Server, Recorder]]]


@pytest.fixture
async def make_server() -> AsyncGenerator[ServerFactory]:
    servers: list[Iec104Server] = []

    async def factory(**kwargs: Any) -> tuple[Iec104Server, Recorder]:
        recorder = Recorder()
        server = Iec104Server(ServerConfig(port=0, host=HOST, **kwargs), recorder)
        await server.start()
        servers.append(server)
        return server, recorder

    yield factory
    for server in servers:
        await server.stop()


async def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def test_startdt_testfr_stopdt(make_server: ServerFactory) -> None:
    server, recorder = await make_server()
    assert server.is_serving
    assert server.port != 0
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()
        await wait_for(lambda: recorder.kinds() == ["started"])
        conn = server.connections[0]
        assert conn.is_started
        assert server.groups["default"].active is conn

        scada.send_u(UFunction.TESTFR_ACT)
        await scada.expect(UFrame(UFunction.TESTFR_CON))

        scada.send_u(UFunction.STOPDT_ACT)
        await scada.expect(UFrame(UFunction.STOPDT_CON))
        await wait_for(lambda: recorder.kinds() == ["started", "stopped"])
        assert server.groups["default"].active is None
        assert "Connection" in repr(conn)
    await wait_for(lambda: not server.connections)
    assert server.statistics.connections_closed == 1
    assert server.statistics.last_error is None


async def test_asdu_exchange_both_directions(make_server: ServerFactory) -> None:
    server, recorder = await make_server()
    async with MockScada(HOST, server.port) as scada:
        await wait_for(lambda: len(server.connections) == 1)
        assert not server.send_to_group("default", ASDU2)  # not started yet
        await scada.start_dt()
        scada.send_asdu(ASDU)
        await asyncio.wait_for(recorder.asdu_event.wait(), 5)
        assert recorder.events[-1][2] == ASDU

        assert server.send_to_group("default", ASDU2)
        # The I-frame acknowledges the received I-frame (N(R)=1).
        await scada.expect(IFrame(0, 1, ASDU2))
        scada.ack()
        conn = server.connections[0]
        await wait_for(lambda: conn.counters.rx_s == 1)
        assert conn.counters.rx_i == 1
        assert conn.counters.tx_i == 1


async def test_handler_exception_does_not_break_connection(
    make_server: ServerFactory,
) -> None:
    server, recorder = await make_server()
    recorder.fail = True
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()
        scada.send_asdu(ASDU)
        await asyncio.wait_for(recorder.asdu_event.wait(), 5)
        scada.send_u(UFunction.TESTFR_ACT)
        await scada.expect(UFrame(UFunction.TESTFR_CON))


async def test_garbage_closes_only_that_connection(make_server: ServerFactory) -> None:
    server, recorder = await make_server()
    async with MockScada(HOST, server.port) as scada:
        scada.send_raw(b"\x00\x01\x02\x03")
        await scada.wait_closed()
    await asyncio.wait_for(recorder.closed_event.wait(), 5)
    assert server.is_serving
    assert "invalid frame" in (server.statistics.last_error or "")
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()


async def test_truncated_frame_then_disconnect(make_server: ServerFactory) -> None:
    server, recorder = await make_server()
    async with MockScada(HOST, server.port) as scada:
        scada.send_raw(bytes.fromhex("68 0e 00 00 00"))
    await asyncio.wait_for(recorder.closed_event.wait(), 5)
    assert server.connections == []
    assert server.is_serving


async def test_whitelist_rejects_client(make_server: ServerFactory) -> None:
    server, _ = await make_server(allowed_clients=parse_networks(["10.0.0.0/8"]))
    async with MockScada(HOST, server.port) as scada:
        await scada.wait_closed()
    assert server.statistics.connections_rejected == 1
    assert "whitelist" in (server.statistics.last_error or "")


async def test_whitelist_allows_client(make_server: ServerFactory) -> None:
    server, _ = await make_server(
        allowed_clients=parse_networks(["10.0.0.0/8", " 127.0.0.1 "])
    )
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()


async def test_connection_limit(make_server: ServerFactory) -> None:
    server, _ = await make_server(max_connections=1)
    async with MockScada(HOST, server.port) as first:
        await first.start_dt()
        async with MockScada(HOST, server.port) as second:
            await second.wait_closed()
        assert server.statistics.connections_rejected == 1
        first.send_u(UFunction.TESTFR_ACT)
        await first.expect(UFrame(UFunction.TESTFR_CON))


async def test_client_outside_all_groups_is_rejected(
    make_server: ServerFactory,
) -> None:
    group = RedundancyGroupConfig("remote", parse_networks(["10.1.0.0/16"]))
    server, _ = await make_server(redundancy_groups=(group,))
    async with MockScada(HOST, server.port) as scada:
        await scada.wait_closed()
    assert "redundancy group" in (server.statistics.last_error or "")


async def test_redundancy_switch_over(make_server: ServerFactory) -> None:
    server, recorder = await make_server(apci=ApciParameters(k=2))
    async with (
        MockScada(HOST, server.port) as first,
        MockScada(HOST, server.port) as second,
    ):
        await first.start_dt()
        await wait_for(lambda: len(server.connections) == 2)
        conn_a = server.groups["default"].active
        assert conn_a is not None
        assert server.send_to_group("default", ASDU2)
        await first.expect(IFrame(0, 0, ASDU2))  # left unacknowledged

        await second.start_dt()
        await wait_for(lambda: server.groups["default"].active is not conn_a)
        assert conn_a.state is DataTransferState.STOPPED
        assert recorder.kinds() == ["started", "stopped", "started"]

        assert server.send_to_group("default", ASDU)
        await second.expect(IFrame(0, 0, ASDU))

        # The late acknowledgement on the old connection is still valid.
        first.send(SFrame(1))
        first.send_u(UFunction.TESTFR_ACT)
        await first.expect(UFrame(UFunction.TESTFR_CON))
        assert not conn_a.closed


async def test_stop_reports_pending_asdus(make_server: ServerFactory) -> None:
    server, recorder = await make_server()
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()
        server.send_to_group("default", ASDU2)
        await scada.expect(IFrame(0, 0, ASDU2))
        await server.stop()
        await scada.wait_closed()
    assert not server.is_serving
    closed = [payload for kind, _, payload in recorder.events if kind == "closed"]
    assert closed == [[ASDU2]]
    await server.stop()  # idempotent


async def test_t3_testfr_over_socket(make_server: ServerFactory) -> None:
    server, _ = await make_server(apci=ApciParameters(t1=3, t2=2, t3=1))
    async with MockScada(HOST, server.port) as scada:
        await scada.expect(UFrame(UFunction.TESTFR_ACT), timeout=3)
        scada.send_u(UFunction.TESTFR_CON)
        await scada.expect(UFrame(UFunction.TESTFR_ACT), timeout=3)


async def test_t1_closes_unresponsive_client(make_server: ServerFactory) -> None:
    server, recorder = await make_server(apci=ApciParameters(t1=2, t2=1, t3=20))
    async with MockScada(HOST, server.port) as scada:
        await scada.start_dt()
        server.send_to_group("default", ASDU2)
        await scada.expect(IFrame(0, 0, ASDU2))
        await scada.wait_closed(timeout=5)
    await asyncio.wait_for(recorder.closed_event.wait(), 5)
    assert "t1 expired" in (server.statistics.last_error or "")


async def test_start_twice_is_noop(make_server: ServerFactory) -> None:
    server, _ = await make_server()
    port = server.port
    await server.start()
    assert server.port == port

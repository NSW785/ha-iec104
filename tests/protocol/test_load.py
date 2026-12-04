"""Server + station over real TCP: resend after reconnect (V-2) and load.

The load test checks the design target of 5000 points (ADR-006 #19).
"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator

import pytest

from iec104proto import asdu as codec
from iec104proto.apci import IFrame, SFrame
from iec104proto.server import Iec104Server, ServerConfig
from iec104proto.station import ControlledStation, PointConfig, StationConfig
from iec104proto.types import Cot, TypeID
from tests.mock_scada import MockScada

pytestmark = pytest.mark.usefixtures("socket_enabled")

HOST = "127.0.0.1"
POINTS = 5000
TYPES = [TypeID.M_SP_NA_1, TypeID.M_DP_NA_1, TypeID.M_ME_NB_1, TypeID.M_ME_NC_1]


@pytest.fixture
async def server() -> AsyncGenerator[tuple[Iec104Server, ControlledStation]]:
    station = ControlledStation(
        StationConfig(1),
        [
            PointConfig(ioa, TYPES[ioa % 4], timestamp=ioa % 2 == 0)
            for ioa in range(1, POINTS + 1)
        ],
    )
    server = Iec104Server(ServerConfig(port=0, host=HOST), station)
    await server.start()
    yield server, station
    await server.stop()


async def objects_until(
    scada: MockScada, count: int, stop_cot: int | None = None
) -> list[codec.Asdu]:
    """Receive ASDUs, acknowledging every 8 I-frames, until ``count`` objects."""
    received: list[codec.Asdu] = []
    objects = unacked = 0
    while objects < count:
        frame = await scada.receive()
        if not isinstance(frame, IFrame):
            continue
        asdu = codec.decode(frame.asdu)
        received.append(asdu)
        if asdu.cot != stop_cot:
            objects += len(asdu.objects)
        unacked += 1
        if unacked >= 8:
            scada.ack()
            unacked = 0
    scada.ack()
    return received


async def test_unacknowledged_event_is_resent_on_next_connection(
    server: tuple[Iec104Server, ControlledStation],
) -> None:
    srv, station = server
    async with MockScada(HOST, srv.port) as first:
        await first.start_dt()
        await first.receive()  # M_EI
        station.update(3, 1)
        event = await first.receive()
        assert isinstance(event, IFrame)
        # closed without acknowledging the event
    async with MockScada(HOST, srv.port) as second:
        await second.start_dt()
        await second.receive()  # M_EI of the new connection
        resent = await second.receive()
        assert isinstance(resent, IFrame)
        assert resent.asdu == event.asdu
        second.ack()


async def test_load_5000_points(server: tuple[Iec104Server, ControlledStation]) -> None:
    srv, station = server
    async with MockScada(HOST, srv.port) as scada:
        await scada.start_dt()
        await scada.receive()  # M_EI
        scada.send(SFrame(scada.vr))

        start = time.perf_counter()
        scada.send_asdu(bytes.fromhex("64 01 06 00 01 00 00 00 00 14"))
        gi = await objects_until(scada, POINTS + 2, stop_cot=None)
        gi_seconds = time.perf_counter() - start
        data = [a for a in gi if a.cot == Cot.INTERROGATED_STATION]
        assert sum(len(a.objects) for a in data) == POINTS
        assert gi[-1].cot == Cot.ACTIVATION_TERMINATION

        start = time.perf_counter()
        for ioa in range(1, POINTS + 1):
            station.update(ioa, 1)
        events = await objects_until(scada, POINTS)
        event_seconds = time.perf_counter() - start
        assert len(events) == POINTS
        assert {a.objects[0].ioa for a in events} == set(range(1, POINTS + 1))
        assert station.events_buffered == 0
    print(
        f"GI of {POINTS} points: {gi_seconds:.2f} s in {len(data)} ASDUs; "
        f"{POINTS} spontaneous events: {event_seconds:.2f} s"
    )
    # Generous bounds: CI machines are slow; this guards against regressions
    # by orders of magnitude, not against small slowdowns.
    assert gi_seconds < 10
    assert event_seconds < 30

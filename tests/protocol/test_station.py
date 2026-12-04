"""Station tests with fake connections and a fixed clock."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from iec104proto import asdu as codec
from iec104proto.asdu import (
    Asdu,
    ClockSync,
    DoublePoint,
    FloatValue,
    Interrogation,
    ScaledValue,
    SinglePoint,
)
from iec104proto.asdu import TestCommand as TsCommand
from iec104proto.cp56 import Cp56Time
from iec104proto.station import ControlledStation, PointConfig, StationConfig
from iec104proto.types import Cot, DoublePointValue, Quality, TypeID

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
GI_ACT = bytes.fromhex("64 01 06 00 01 00 00 00 00 14")


@dataclass(eq=False)  # hashable by identity, like a real connection
class FakeConn:
    group: str = "default"
    is_started: bool = True
    sent: list[bytes] = field(default_factory=list)

    def send_asdu(self, asdu: bytes) -> None:
        self.sent.append(asdu)

    def decoded(self) -> list[Asdu]:
        return [codec.decode(raw) for raw in self.sent]


POINTS = [
    PointConfig(1, TypeID.M_SP_NA_1, timestamp=True),
    PointConfig(2, TypeID.M_DP_NA_1),
    PointConfig(3, TypeID.M_ME_NB_1),
    PointConfig(4, TypeID.M_ME_NC_1, deadband_abs=0.5),
    PointConfig(
        5, TypeID.M_ME_NC_1, deadband_pct=10, range_min=0, range_max=200, cyclic_s=60
    ),
]


def make(
    points: list[PointConfig] = POINTS, **kwargs: object
) -> tuple[ControlledStation, FakeConn]:
    station = ControlledStation(
        StationConfig(common_address=1, **kwargs),  # type: ignore[arg-type]
        points,
        clock=lambda: NOW,
    )
    conn = FakeConn()
    station.data_transfer_started(conn)
    conn.sent.clear()  # M_EI
    return station, conn


def test_general_interrogation() -> None:
    station, conn = make()
    station.update(1, True, spontaneous=False)
    station.update(2, DoublePointValue.ON, spontaneous=False)
    station.update(3, 42, spontaneous=False)
    station.update(4, 1.5, spontaneous=False)
    # point 5 never updated: invalid with value 0
    station.asdu_received(conn, bytes.fromhex("64 01 06 09 ff ff 00 00 00 14"))
    assert conn.sent == [
        bytes.fromhex("64 01 07 09 01 00 00 00 00 14"),  # ACT_CON, own CA
        bytes.fromhex("01 01 14 09 01 00 01 00 00 01"),
        bytes.fromhex("03 01 14 09 01 00 02 00 00 02"),
        bytes.fromhex("0b 01 14 09 01 00 03 00 00 2a 00 00"),
        bytes.fromhex(
            "0d 02 14 09 01 00 04 00 00 00 00 c0 3f 00 05 00 00 00 00 00 00 80"
        ),
        bytes.fromhex("64 01 0a 09 01 00 00 00 00 14"),  # ACT_TERM
    ]
    assert station.statistics.interrogations == 1


def test_group_interrogation_and_deactivation_are_negative() -> None:
    station, conn = make()
    station.asdu_received(conn, bytes.fromhex("64 01 06 00 01 00 00 00 00 15"))
    station.asdu_received(conn, bytes.fromhex("64 01 08 00 01 00 00 00 00 14"))
    assert conn.sent == [
        bytes.fromhex("64 01 47 00 01 00 00 00 00 15"),
        bytes.fromhex("64 01 49 00 01 00 00 00 00 14"),
    ]


@pytest.mark.parametrize(
    ("request_hex", "reply_hex"),
    [
        # M_IT_TB_1 is not supported: unknown type
        ("25 01 06 00 01 00 01 00 00 01", "25 01 6c 00 01 00 01 00 00 01"),
        # monitoring type in control direction: unknown type
        ("01 01 03 00 01 00 01 00 00 01", "01 01 6c 00 01 00 01 00 00 01"),
        # wrong common address
        ("64 01 06 00 02 00 00 00 00 14", "64 01 6e 00 02 00 00 00 00 14"),
        # broadcast is not allowed for the test command
        (
            "6b 01 06 00 ff ff 00 00 00 00 00 00 00 00 00 01 01 1a",
            "6b 01 6e 00 ff ff 00 00 00 00 00 00 00 00 00 01 01 1a",
        ),
        # GI with spontaneous cause
        ("64 01 03 00 01 00 00 00 00 14", "64 01 6d 00 01 00 00 00 00 14"),
        # GI with IOA 5
        ("64 01 06 00 01 00 05 00 00 14", "64 01 6f 00 01 00 05 00 00 14"),
    ],
)
def test_rejections(request_hex: str, reply_hex: str) -> None:
    station, conn = make()
    station.asdu_received(conn, bytes.fromhex(request_hex))
    assert conn.sent == [bytes.fromhex(reply_hex)]
    assert station.statistics.asdus_rejected == 1


@pytest.mark.parametrize(
    "request_hex",
    ["64 01 06", "64 01 06 00 01 00 00 00 00", "67 01 06 00 01 00 00 00 00 00 00 00"],
)
def test_malformed_asdus_are_dropped(request_hex: str) -> None:
    station, conn = make()
    station.asdu_received(conn, bytes.fromhex(request_hex))
    assert conn.sent == []
    assert station.statistics.asdus_rejected == 1


def test_spontaneous_with_time_tag_and_change_detection() -> None:
    station, conn = make()
    station.update(1, False, spontaneous=False)
    assert station.update(1, True, time=NOW) is True
    assert conn.sent == [
        bytes.fromhex("1e 01 03 00 01 00 01 00 00 01 00 00 00 0c 41 0c 1a")
    ]
    assert station.update(1, True) is False  # unchanged
    assert station.update(1, None, Quality.IV) is True  # quality only
    assert conn.decoded()[-1].objects[0] == SinglePoint(
        1, True, Quality.IV, Cp56Time.from_datetime(NOW)
    )


def test_spontaneous_without_time_tag() -> None:
    station, conn = make()
    station.update(3, 7)
    station.update(2, DoublePointValue.OFF)
    assert conn.decoded() == [
        Asdu(TypeID.M_ME_NB_1, Cot.SPONTANEOUS, 1, (ScaledValue(3, 7),)),
        Asdu(
            TypeID.M_DP_NA_1,
            Cot.SPONTANEOUS,
            1,
            (DoublePoint(2, DoublePointValue.OFF),),
        ),
    ]
    assert station.statistics.events_sent == 2


def test_absolute_deadband() -> None:
    station, _ = make()
    station.update(4, 10.0, spontaneous=False)
    assert not station.update(4, 10.4)
    assert station.update(4, 10.5)  # reference is the last sent value, 10.0
    assert not station.update(4, 10.9)
    assert station.update(4, 10.0)


def test_percent_deadband() -> None:
    station, _ = make()
    station.update(5, 100.0, spontaneous=False)
    assert not station.update(5, 119.0)  # 10 % of 0..200 = 20
    assert station.update(5, 80.0)


def test_event_buffer_and_end_of_init() -> None:
    station = ControlledStation(
        StationConfig(common_address=1, event_buffer_size=2), POINTS, lambda: NOW
    )
    for value in (1, 2, 3):
        station.update(3, value)
    assert station.events_buffered == 2
    assert station.statistics.buffer_overflows == 1

    conn = FakeConn()
    station.data_transfer_started(conn)
    assert conn.sent == [
        bytes.fromhex("46 01 04 00 01 00 00 00 00 00"),  # M_EI, COI 0
        bytes.fromhex("0b 01 03 00 01 00 03 00 00 02 00 00"),
        bytes.fromhex("0b 01 03 00 01 00 03 00 00 03 00 00"),
    ]
    assert station.events_buffered == 0

    # Restart on the same connection: no second M_EI.
    station.data_transfer_stopped(conn, [])
    station.data_transfer_started(conn)
    assert len(conn.sent) == 3

    # A new connection gets its own M_EI; closing removes the active one.
    station.connection_closed(conn, [])
    other = FakeConn()
    station.data_transfer_started(other)
    assert other.sent == [bytes.fromhex("46 01 04 00 01 00 00 00 00 00")]


def test_end_of_init_disabled_and_not_started_connection() -> None:
    station = ControlledStation(
        StationConfig(common_address=1, send_end_of_init=False), POINTS
    )
    conn = FakeConn(is_started=False)
    station.data_transfer_started(conn)
    station.asdu_received(conn, GI_ACT)
    assert conn.sent == []


def test_redundancy_groups_have_separate_buffers() -> None:
    station = ControlledStation(StationConfig(1, groups=("a", "b")), POINTS)
    conn_a = FakeConn(group="a")
    station.data_transfer_started(conn_a)
    station.update(3, 1)
    assert len(conn_a.sent) == 2  # M_EI + event
    assert station.events_buffered == 1  # for group b


def test_cyclic_transmission() -> None:
    station, conn = make()
    station.update(5, 12.5, spontaneous=False)
    assert station.poll_cyclic(0.0) == 60.0  # due was never set: sent now
    assert conn.decoded() == [
        Asdu(TypeID.M_ME_NC_1, Cot.PERIODIC, 1, (FloatValue(5, 12.5),))
    ]
    assert station.poll_cyclic(30.0) == 60.0
    assert len(conn.sent) == 1
    assert station.poll_cyclic(200.0) == 260.0  # fell behind: no burst
    assert len(conn.sent) == 2


async def test_cyclic_timer() -> None:
    station, conn = make([PointConfig(1, TypeID.M_ME_NC_1, cyclic_s=0.01)])
    station.start()
    station.start()  # idempotent
    await asyncio.sleep(0.05)
    station.stop()
    sent = len(conn.sent)
    assert sent >= 2
    await asyncio.sleep(0.03)
    assert len(conn.sent) == sent
    make([PointConfig(1, TypeID.M_SP_NA_1)])[0].start()  # no cyclic points


def test_clock_sync_and_offset() -> None:
    station, conn = make(apply_clock_offset=True)
    scada_time = Cp56Time.from_datetime(NOW + timedelta(seconds=90))
    request = Asdu(TypeID.C_CS_NA_1, Cot.ACTIVATION, 1, (ClockSync(0, scada_time),))
    station.asdu_received(conn, request.encode())
    assert conn.decoded() == [
        Asdu(TypeID.C_CS_NA_1, Cot.ACTIVATION_CON, 1, (ClockSync(0, scada_time),))
    ]
    assert station.statistics.clock_deviation == 90.0
    station.update(1, True)
    assert conn.decoded()[-1].objects[0].time == scada_time  # type: ignore[union-attr]


def test_clock_sync_without_offset_and_invalid_time() -> None:
    station, conn = make()
    scada_time = Cp56Time.from_datetime(NOW - timedelta(seconds=2))
    sync = Asdu(TypeID.C_CS_NA_1, Cot.ACTIVATION, 0xFFFF, (ClockSync(0, scada_time),))
    station.asdu_received(conn, sync.encode())
    station.update(1, True)
    assert conn.decoded()[-1].objects[0].time == Cp56Time.from_datetime(NOW)  # type: ignore[union-attr]
    assert station.statistics.clock_deviation == -2.0

    invalid = Cp56Time(scada_time.wall, invalid=True)
    sync = Asdu(TypeID.C_CS_NA_1, Cot.ACTIVATION, 1, (ClockSync(0, invalid),))
    station.asdu_received(conn, sync.encode())
    assert conn.decoded()[-1].negative


def test_test_command_is_echoed() -> None:
    station, conn = make()
    obj = TsCommand(0, 0xBEEF, Cp56Time.from_datetime(NOW))
    station.asdu_received(
        conn, Asdu(TypeID.C_TS_TA_1, Cot.ACTIVATION, 1, (obj,), originator=3).encode()
    )
    assert conn.decoded() == [
        Asdu(TypeID.C_TS_TA_1, Cot.ACTIVATION_CON, 1, (obj,), originator=3)
    ]


def test_interrogation_object_round_trip_helpers() -> None:
    station, _ = make()
    assert 1 in station
    assert 99 not in station
    with pytest.raises(KeyError):
        station.update(99, 1)
    assert Interrogation().qoi == 20


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"ioa": 0, "type_id": TypeID.M_SP_NA_1}, "IOA"),
        ({"ioa": 1, "type_id": TypeID.C_IC_NA_1}, "monitoring"),
        ({"ioa": 1, "type_id": TypeID.M_SP_TB_1}, "monitoring"),
        ({"ioa": 1, "type_id": TypeID.M_ME_NC_1, "cyclic_s": -1}, "negative"),
        ({"ioa": 1, "type_id": TypeID.M_SP_NA_1, "deadband_abs": 1}, "measured"),
        ({"ioa": 1, "type_id": TypeID.M_ME_NC_1, "deadband_pct": 5}, "range"),
    ],
)
def test_point_config_validation(kwargs: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        PointConfig(**kwargs)  # type: ignore[arg-type]


def test_station_config_validation() -> None:
    with pytest.raises(ValueError, match="common address"):
        StationConfig(common_address=0xFFFF)
    with pytest.raises(ValueError, match="event_buffer_size"):
        StationConfig(common_address=1, event_buffer_size=0)
    with pytest.raises(ValueError, match="duplicate"):
        ControlledStation(StationConfig(1), [POINTS[0], POINTS[0]])


def test_unacknowledged_events_are_resent_after_reconnect() -> None:
    station, conn = make()
    gi_data = bytes.fromhex("01 01 14 00 01 00 01 00 00 01")
    event1 = bytes.fromhex("0b 01 03 00 01 00 03 00 00 01 00 00")
    event2 = bytes.fromhex("01 01 0b 00 01 00 01 00 00 01")  # COT 11
    station.connection_closed(conn, [gi_data, event1, event2])
    assert station.events_buffered == 2
    station.update(3, 5)  # newer event goes after the requeued ones
    other = FakeConn()
    station.data_transfer_started(other)
    assert other.sent[1:] == [
        event1,
        event2,
        bytes.fromhex("0b 01 03 00 01 00 03 00 00 05 00 00"),
    ]

    # Stopped (redundancy switch-over) while another connection is active:
    # never-sent events go straight to the active connection.
    third = FakeConn()
    station.data_transfer_stopped(third, [event1])
    assert other.sent[-1] == event1


def test_requeue_respects_buffer_size() -> None:
    station = ControlledStation(StationConfig(1, event_buffer_size=2), POINTS)
    station.update(3, 1)
    conn = FakeConn()
    events = [bytes([11, 1, 3, 0, 1, 0, 3, 0, 0, i, 0, 0]) for i in range(3)]
    station.connection_closed(conn, events)
    assert station.events_buffered == 2
    assert station.statistics.buffer_overflows == 2
    station.connection_closed(conn, [b"\x01"])  # too short: ignored
    assert station.events_buffered == 2

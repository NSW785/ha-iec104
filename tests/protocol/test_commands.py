"""Command and setpoint handling in the station (direct, SbO, confirmations)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from iec104proto import asdu as codec
from iec104proto.asdu import Asdu, Command, InfoObject, Setpoint
from iec104proto.cp56 import Cp56Time
from iec104proto.station import (
    CommandConfig,
    CommandRequest,
    ControlledStation,
    PointConfig,
    StationConfig,
)
from iec104proto.types import Cot, TypeID
from tests.protocol.test_station import NOW, FakeConn

POINTS = [PointConfig(1, TypeID.M_SP_NA_1), PointConfig(2, TypeID.M_DP_NA_1)]
COMMANDS = [
    CommandConfig(10, TypeID.C_SC_NA_1, feedback_ioa=1),
    CommandConfig(11, TypeID.C_DC_NA_1, select_before_operate=True, feedback_ioa=2),
    CommandConfig(12, TypeID.C_RC_NA_1, act_term=False),
    CommandConfig(13, TypeID.C_SE_NA_1),
    CommandConfig(14, TypeID.C_SE_NB_1),
    CommandConfig(15, TypeID.C_SE_NC_1),
]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@dataclass
class App:
    requests: list[CommandRequest] = field(default_factory=list)
    fail: Exception | None = None
    gate: asyncio.Event | None = None
    during: list[tuple[int, object]] = field(default_factory=list)
    station: ControlledStation | None = None

    async def __call__(self, request: CommandRequest) -> None:
        self.requests.append(request)
        assert self.station is not None
        for ioa, value in self.during:  # state changes while the service runs
            self.station.update(ioa, value)  # type: ignore[arg-type]
        if self.gate is not None:
            await self.gate.wait()
        if self.fail is not None:
            raise self.fail


@dataclass
class Rig:
    station: ControlledStation
    conn: FakeConn
    app: App
    clock: Clock

    def send(
        self, type_id: TypeID, obj: InfoObject, cot: int = Cot.ACTIVATION
    ) -> bytes:
        raw = Asdu(type_id, cot, 1, (obj,)).encode()
        self.station.asdu_received(self.conn, raw)
        return raw


def make(on_command: bool = True, **kwargs: object) -> Rig:
    app, clock = App(), Clock()
    station = ControlledStation(
        StationConfig(1, **kwargs),  # type: ignore[arg-type]
        POINTS,
        lambda: NOW,
        commands=COMMANDS,
        on_command=app if on_command else None,
        monotonic_clock=clock,
    )
    app.station = station
    for ioa in (1, 2):
        station.update(ioa, 1, spontaneous=False)
    conn = FakeConn()
    station.data_transfer_started(conn)
    conn.sent.clear()
    return Rig(station, conn, app, clock)


def con(raw: bytes, *, negative: bool = False) -> bytes:
    return codec.mirror(raw, Cot.ACTIVATION_CON, negative=negative)


def term(raw: bytes) -> bytes:
    return codec.mirror(raw, Cot.ACTIVATION_TERMINATION, negative=False)


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_direct_single_command() -> None:
    rig = make()
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    assert rig.conn.sent == []  # ACT_CON only after the callback returned
    await settle()
    assert rig.conn.sent == [con(raw), term(raw)]
    assert rig.app.requests == [CommandRequest(10, TypeID.C_SC_NA_1, True)]
    assert rig.station.statistics.commands == 1


TIME = Cp56Time.from_datetime(NOW)


@pytest.mark.parametrize(
    ("type_id", "obj", "expected"),
    [
        (
            TypeID.C_SC_NA_1,
            Command(10, 0, qualifier=3),
            CommandRequest(10, TypeID.C_SC_NA_1, False, 3),
        ),
        (
            TypeID.C_SC_TA_1,
            Command(10, 1, time=TIME),
            CommandRequest(10, TypeID.C_SC_TA_1, True, 0, TIME),
        ),
        (TypeID.C_RC_NA_1, Command(12, 2), CommandRequest(12, TypeID.C_RC_NA_1, 2)),
        (
            TypeID.C_SE_NA_1,
            Setpoint(13, 0.5),
            CommandRequest(13, TypeID.C_SE_NA_1, 0.5),
        ),
        (TypeID.C_SE_NB_1, Setpoint(14, -7), CommandRequest(14, TypeID.C_SE_NB_1, -7)),
        (
            TypeID.C_SE_TC_1,
            Setpoint(15, 21.5, time=TIME),
            CommandRequest(15, TypeID.C_SE_TC_1, 21.5, 0, TIME),
        ),
    ],
)
async def test_command_values(
    type_id: TypeID, obj: InfoObject, expected: CommandRequest
) -> None:
    rig = make()
    rig.send(type_id, obj)
    await settle()
    assert rig.app.requests == [expected]
    assert type(rig.app.requests[0].value) is type(expected.value)


async def test_without_act_term() -> None:
    rig = make()
    raw = rig.send(TypeID.C_RC_NA_1, Command(12, 1))
    await settle()
    assert rig.conn.sent == [con(raw)]


async def test_failing_callback_gives_negative_confirmation() -> None:
    rig = make()
    rig.app.fail = RuntimeError("service failed")
    raw = rig.send(TypeID.C_SE_NC_1, Setpoint(15, 1.0))
    await settle()
    assert rig.conn.sent == [con(raw, negative=True)]
    assert rig.station.statistics.commands_failed == 1
    assert rig.station.statistics.last_error == "command 15 failed: service failed"


async def test_callback_timeout() -> None:
    rig = make(command_timeout=0.01)
    rig.app.gate = asyncio.Event()
    raw = rig.send(TypeID.C_SE_NC_1, Setpoint(15, 1.0))
    await asyncio.sleep(0.05)
    assert rig.conn.sent == [con(raw, negative=True)]
    assert rig.station.statistics.last_error == "command 15 failed: TimeoutError"


async def test_select_before_operate() -> None:
    rig = make()
    select = rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True))
    assert rig.conn.sent == [con(select)]
    assert rig.app.requests == []
    execute = rig.send(TypeID.C_DC_NA_1, Command(11, 2))
    await settle()
    assert rig.conn.sent[1:] == [con(execute), term(execute)]
    assert rig.app.requests == [CommandRequest(11, TypeID.C_DC_NA_1, 2)]


async def test_select_before_operate_errors() -> None:
    rig = make()
    raw = rig.send(TypeID.C_DC_NA_1, Command(11, 2))  # execute without select
    assert rig.conn.sent[-1] == con(raw, negative=True)

    rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True))
    raw = rig.send(TypeID.C_DC_NA_1, Command(11, 1))  # differs from select
    assert rig.conn.sent[-1] == con(raw, negative=True)

    rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True))
    rig.clock.now += 10.5  # select timeout 10 s
    raw = rig.send(TypeID.C_DC_NA_1, Command(11, 2))
    assert rig.conn.sent[-1] == con(raw, negative=True)

    other = FakeConn()
    rig.station.asdu_received(
        other,
        Asdu(TypeID.C_DC_NA_1, Cot.ACTIVATION, 1, (Command(11, 2, True),)).encode(),
    )
    raw = rig.send(TypeID.C_DC_NA_1, Command(11, 2))  # selected by another client
    assert rig.conn.sent[-1] == con(raw, negative=True)

    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1, select=True))  # direct point
    assert rig.conn.sent[-1] == con(raw, negative=True)
    await settle()
    assert rig.app.requests == []


async def test_deactivation_cancels_selection() -> None:
    rig = make()
    rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True))
    deact = rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True), Cot.DEACTIVATION)
    assert rig.conn.sent[-1] == codec.mirror(
        deact, Cot.DEACTIVATION_CON, negative=False
    )
    raw = rig.send(TypeID.C_DC_NA_1, Command(11, 2))
    assert rig.conn.sent[-1] == con(raw, negative=True)
    deact = rig.send(TypeID.C_DC_NA_1, Command(11, 2), Cot.DEACTIVATION)
    assert rig.conn.sent[-1] == codec.mirror(deact, Cot.DEACTIVATION_CON, negative=True)


@pytest.mark.parametrize(
    ("request_hex", "reply_hex"),
    [
        # unknown IOA 99
        ("2d 01 06 00 01 00 63 00 00 01", "2d 01 6f 00 01 00 63 00 00 01"),
        # C_DC_NA_1 to the single command point 10
        ("2e 01 06 00 01 00 0a 00 00 02", "2e 01 6f 00 01 00 0a 00 00 02"),
        # global common address is not allowed for commands
        ("2d 01 06 00 ff ff 0a 00 00 01", "2d 01 6e 00 ff ff 0a 00 00 01"),
        # spontaneous cause
        ("2d 01 03 00 01 00 0a 00 00 01", "2d 01 6d 00 01 00 0a 00 00 01"),
        # two objects in one command
        (
            "2d 02 06 00 01 00 0a 00 00 01 0a 00 00 01",
            "2d 02 6f 00 01 00 0a 00 00 01 0a 00 00 01",
        ),
    ],
)
def test_command_rejections(request_hex: str, reply_hex: str) -> None:
    rig = make()
    rig.station.asdu_received(rig.conn, bytes.fromhex(request_hex))
    assert rig.conn.sent == [bytes.fromhex(reply_hex)]


@pytest.mark.parametrize(
    ("type_id", "obj"),
    [
        (TypeID.C_DC_NA_1, Command(11, 0, select=True)),  # DCS 0 not permitted
        (TypeID.C_RC_NA_1, Command(12, 3)),  # RCS 3 not permitted
        (TypeID.C_SE_NC_1, Setpoint(15, float("nan"))),
    ],
)
async def test_invalid_values(type_id: TypeID, obj: InfoObject) -> None:
    rig = make()
    raw = rig.send(type_id, obj)
    await settle()
    assert rig.conn.sent == [con(raw, negative=True)]


async def test_qualifier_ignored_or_rejected() -> None:
    rig = make()
    rig.send(TypeID.C_SC_NA_1, Command(10, 1, qualifier=1))
    await settle()
    assert len(rig.app.requests) == 1
    rig = make(reject_qualifier=True)
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1, qualifier=1))
    assert rig.conn.sent == [con(raw, negative=True)]


async def test_busy_point_and_missing_handler() -> None:
    rig = make()
    rig.app.gate = asyncio.Event()
    first = rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    await settle()
    second = rig.send(TypeID.C_SC_NA_1, Command(10, 0))
    assert rig.conn.sent == [con(second, negative=True)]
    rig.app.gate.set()
    await settle()
    assert rig.conn.sent[1:] == [con(first), term(first)]

    rig = make(on_command=False)
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    assert rig.conn.sent == [con(raw, negative=True)]


async def test_outdated_time_tagged_command_is_ignored() -> None:
    rig = make(max_command_age=5)
    old = Cp56Time.from_datetime(NOW - timedelta(seconds=60))
    rig.send(TypeID.C_SC_TA_1, Command(10, 1, time=old))
    await settle()
    assert rig.conn.sent == []
    rig.send(TypeID.C_SC_TA_1, Command(10, 1, time=TIME))
    await settle()
    assert len(rig.app.requests) == 1


SP_OFF_RETURN = bytes.fromhex("01 01 0b 00 01 00 01 00 00 00")  # IOA 1 off, COT 11


async def test_return_information_during_execution() -> None:
    rig = make()
    rig.app.during = [(1, False)]
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 0))
    await settle()
    assert rig.conn.sent == [con(raw), SP_OFF_RETURN, term(raw)]


async def test_return_information_after_execution_and_window() -> None:
    rig = make()
    rig.send(TypeID.C_SC_NA_1, Command(10, 0))
    await settle()
    rig.conn.sent.clear()
    rig.clock.now += 29
    rig.station.update(1, False)
    rig.station.update(1, True)
    assert [raw[2] for raw in rig.conn.sent] == [Cot.RETURN_REMOTE, Cot.SPONTANEOUS]

    rig.send(TypeID.C_SC_NA_1, Command(10, 0))
    await settle()
    rig.conn.sent.clear()
    rig.clock.now += 31  # return window 30 s
    rig.station.update(1, False)
    assert [raw[2] for raw in rig.conn.sent] == [Cot.SPONTANEOUS]


async def test_failed_command_change_is_spontaneous() -> None:
    rig = make()
    rig.app.during = [(1, False)]
    rig.app.fail = RuntimeError()
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 0))
    await settle()
    assert rig.conn.sent == [
        con(raw, negative=True),
        bytes.fromhex("01 01 03 00 01 00 01 00 00 00"),
    ]


async def test_stop_cancels_running_commands() -> None:
    rig = make()
    rig.app.gate = asyncio.Event()
    rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    await settle()
    rig.station.stop()
    await settle()
    assert rig.conn.sent == []
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1))  # no longer busy
    rig.app.gate.set()
    await settle()
    assert rig.conn.sent == [con(raw), term(raw)]


def test_command_config_validation() -> None:
    with pytest.raises(ValueError, match="IOA"):
        CommandConfig(0, TypeID.C_SC_NA_1)
    with pytest.raises(ValueError, match="command type"):
        CommandConfig(1, TypeID.C_SC_TA_1)
    with pytest.raises(ValueError, match="duplicate"):
        ControlledStation(
            StationConfig(1), POINTS, commands=[CommandConfig(1, TypeID.C_SC_NA_1)]
        )
    with pytest.raises(ValueError, match="feedback"):
        ControlledStation(
            StationConfig(1),
            POINTS,
            commands=[CommandConfig(9, TypeID.C_SC_NA_1, feedback_ioa=5)],
        )


async def test_test_bit_is_never_executed() -> None:
    rig = make()
    raw = Asdu(
        TypeID.C_SC_NA_1, Cot.ACTIVATION, 1, (Command(10, 1),), test=True
    ).encode()
    rig.station.asdu_received(rig.conn, raw)
    await settle()
    assert rig.conn.sent == [con(raw, negative=True)]
    assert raw[2] & 0x80  # T bit mirrored
    assert rig.app.requests == []

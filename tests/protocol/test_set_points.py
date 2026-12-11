"""Replacing the point list of a running station (docs/SETUP_UX.md, 3.6)."""

from __future__ import annotations

import asyncio

import pytest

from iec104proto import asdu as codec
from iec104proto.asdu import Command, FloatValue, InfoObject, SinglePoint
from iec104proto.station import CommandConfig, ControlledStation, PointConfig
from iec104proto.types import GOOD, Cot, Quality, TypeID
from tests.protocol.test_commands import COMMANDS, POINTS, con, make, settle
from tests.protocol.test_station import GI_ACT, FakeConn
from tests.protocol.test_station import make as make_station


def gi_objects(station: ControlledStation, conn: FakeConn) -> list[InfoObject]:
    """Run a station interrogation and return the reported objects."""
    conn.sent.clear()
    station.asdu_received(conn, GI_ACT)
    replies = conn.decoded()
    return [obj for asdu in replies[1:-1] for obj in asdu.objects]


def test_kept_points_keep_value_new_points_start_invalid() -> None:
    station, conn = make_station([PointConfig(1, TypeID.M_SP_NA_1)])
    station.update(1, True, spontaneous=False)
    station.set_points(
        [PointConfig(1, TypeID.M_SP_NA_1), PointConfig(7, TypeID.M_ME_NC_1)]
    )
    assert 7 in station
    assert gi_objects(station, conn) == [
        SinglePoint(1, True, GOOD),
        FloatValue(7, 0.0, Quality.IV),
    ]
    assert conn.sent  # connection untouched, still sending


def test_type_change_resets_point_and_removed_points_vanish() -> None:
    station, conn = make_station(
        [PointConfig(1, TypeID.M_SP_NA_1), PointConfig(2, TypeID.M_SP_NA_1)]
    )
    station.update(1, True, spontaneous=False)
    station.set_points([PointConfig(1, TypeID.M_ME_NC_1)])
    assert 2 not in station
    assert gi_objects(station, conn) == [FloatValue(1, 0.0, Quality.IV)]
    with pytest.raises(KeyError):
        station.update(2, True)


def test_changed_config_keeps_deadband_reference() -> None:
    station, _ = make_station([PointConfig(4, TypeID.M_ME_NC_1)])
    station.update(4, 10.0, spontaneous=False)
    station.set_points([PointConfig(4, TypeID.M_ME_NC_1, deadband_abs=1.0)])
    assert not station.update(4, 10.5)  # below the new deadband
    assert station.update(4, 11.0)


def test_invalid_list_changes_nothing() -> None:
    station, _ = make_station([PointConfig(1, TypeID.M_SP_NA_1)])
    with pytest.raises(ValueError, match="duplicate IOA"):
        station.set_points(
            [PointConfig(5, TypeID.M_SP_NA_1), PointConfig(5, TypeID.M_SP_NA_1)]
        )
    with pytest.raises(ValueError, match="feedback IOA"):
        station.set_points(
            [PointConfig(5, TypeID.M_SP_NA_1)],
            [CommandConfig(6, TypeID.C_SC_NA_1, feedback_ioa=1)],
        )
    assert 1 in station
    assert 5 not in station


def test_pending_selection_of_changed_command_is_discarded() -> None:
    rig = make()
    select = rig.send(TypeID.C_DC_NA_1, Command(11, 2, select=True))
    assert rig.conn.sent == [con(select)]
    # Same list again: the selection stays valid.
    rig.station.set_points(POINTS, COMMANDS)
    assert 11 in rig.station._rt.selections
    # Command 11 changed (no longer SbO): the selection is dropped.
    changed = [
        CommandConfig(11, TypeID.C_DC_NA_1, feedback_ioa=2) if c.ioa == 11 else c
        for c in COMMANDS
    ]
    rig.station.set_points(POINTS, changed)
    assert 11 not in rig.station._rt.selections


def test_removed_command_point_is_unknown_ioa() -> None:
    rig = make()
    rig.station.set_points(POINTS, [c for c in COMMANDS if c.ioa != 10])
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    assert rig.conn.sent == [codec.mirror(raw, Cot.UNKNOWN_IOA, negative=True)]


async def test_feedback_point_removed_while_command_runs() -> None:
    rig = make()
    rig.app.gate = asyncio.Event()
    raw = rig.send(TypeID.C_SC_NA_1, Command(10, 1))
    await settle()
    rig.station.update(1, 0)  # status changes while the service runs
    rig.station.set_points(
        [PointConfig(2, TypeID.M_DP_NA_1)],
        [c for c in COMMANDS if c.feedback_ioa != 1],
    )
    rig.app.gate.set()
    await settle()
    # ACT_CON and ACT_TERM still arrive; no return information for IOA 1.
    assert [codec.decode(r).cot for r in rig.conn.sent] == [
        Cot.ACTIVATION_CON,
        Cot.ACTIVATION_TERMINATION,
    ]
    assert rig.conn.sent[0] == con(raw)


async def test_cyclic_restarts_with_new_interval() -> None:
    station, conn = make_station([PointConfig(1, TypeID.M_SP_NA_1)])
    station.start()  # nothing cyclic yet: no timer
    assert station._rt.timer is None
    station.set_points([PointConfig(4, TypeID.M_ME_NC_1, cyclic_s=60)])
    assert station._rt.timer is None  # still not started
    station.start()
    first = station._rt.timer
    assert first is not None
    station.set_points([PointConfig(4, TypeID.M_ME_NC_1, cyclic_s=5)])
    second = station._rt.timer
    assert second is not None
    assert second is not first
    assert first.cancelled()
    assert station._cyclic[0].interval == 5
    station.stop()
    assert not conn.sent

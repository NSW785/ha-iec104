"""Tests for the command -> service mapping."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.iec104.commands import service_call
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.iec104proto.station import CommandRequest
from custom_components.iec104.iec104proto.types import TypeID


def req(type_id: TypeID, value: bool | float) -> CommandRequest:
    return CommandRequest(1, type_id, value)


SC, DC, RC = TypeID.C_SC_NA_1, TypeID.C_DC_NA_1, TypeID.C_RC_NA_1


@pytest.mark.parametrize(
    ("dp", "request_", "expected"),
    [
        (
            Datapoint(1, "C_SC_NA_1", "switch.a"),
            req(SC, True),
            ("switch", "turn_on", {}),
        ),
        (
            Datapoint(1, "C_SC_NA_1", "switch.a"),
            req(SC, False),
            ("switch", "turn_off", {}),
        ),
        (
            Datapoint(1, "C_SC_NA_1", "switch.a", invert=True),
            req(SC, True),
            ("switch", "turn_off", {}),
        ),
        (Datapoint(1, "C_DC_NA_1", "cover.a"), req(DC, 2), ("cover", "open_cover", {})),
        (
            Datapoint(1, "C_DC_NA_1", "cover.a"),
            req(DC, 1),
            ("cover", "close_cover", {}),
        ),
        (Datapoint(1, "C_DC_NA_1", "valve.a"), req(DC, 2), ("valve", "open_valve", {})),
        (
            Datapoint(1, "C_RC_NA_1", "counter.a"),
            req(RC, 1),
            ("counter", "decrement", {}),
        ),
        (
            Datapoint(
                1, "C_SC_NA_1", "light.a", service_on="script.on", service_data={"x": 1}
            ),
            req(SC, True),
            ("script", "on", {"x": 1}),
        ),
        (
            Datapoint(1, "C_SE_NC_1", "water_heater.a"),
            req(TypeID.C_SE_NC_1, 55.0),
            ("water_heater", "set_temperature", {"temperature": 55.0}),
        ),
        (
            Datapoint(
                1,
                "C_SE_NB_1",
                "fan.a",
                service="set_percentage",
                value_key="percentage",
                offset=10,
            ),
            req(TypeID.C_SE_NB_1, 60),
            ("fan", "set_percentage", {"percentage": 50.0}),
        ),
    ],
)
def test_service_call(
    dp: Datapoint, request_: CommandRequest, expected: tuple[str, str, dict[str, Any]]
) -> None:
    assert service_call(dp, request_) == expected


@pytest.mark.parametrize(
    ("dp", "request_"),
    [
        (Datapoint(1, "C_SC_NA_1", "button.a"), req(SC, False)),  # press has no OFF
        (Datapoint(1, "C_RC_NA_1", "light.a"), req(RC, 2)),  # no step default
        (Datapoint(1, "C_SE_NC_1", "light.a"), req(TypeID.C_SE_NC_1, 1.0)),
    ],
)
def test_no_service(dp: Datapoint, request_: CommandRequest) -> None:
    with pytest.raises(ValueError, match="no service"):
        service_call(dp, request_)


def test_command_config() -> None:
    dp = Datapoint(
        9, "C_DC_NA_1", "cover.a", select_before_operate=True, feedback_ioa=3
    )
    assert dp.is_command
    cfg = dp.command_config()
    assert (cfg.ioa, cfg.type_id, cfg.select_before_operate, cfg.feedback_ioa) == (
        9,
        TypeID.C_DC_NA_1,
        True,
        3,
    )

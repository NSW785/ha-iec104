"""End-to-end commands: SCADA command -> HA service -> ACT_CON / ACT_TERM.

M4 acceptance: every command type reaches the correct HA service; error
paths are verified.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.iec104proto import asdu as codec
from custom_components.iec104.iec104proto.asdu import Asdu, Command, Setpoint
from custom_components.iec104.iec104proto.cp56 import Cp56Time
from custom_components.iec104.iec104proto.types import Cot, TypeID
from tests.ha.scada import COMMON_ADDRESS, connected_scada

pytestmark = pytest.mark.usefixtures("socket_enabled")

TIME = Cp56Time(datetime(2026, 12, 1, 12, 0))  # age is not checked by default

DATAPOINTS = [
    Datapoint(100, "M_SP_NA_1", "switch.pump"),
    Datapoint(500, "C_SC_NA_1", "switch.pump", feedback_ioa=100),
    Datapoint(501, "C_DC_NA_1", "cover.gate", select_before_operate=True),
    Datapoint(502, "C_RC_NA_1", "input_number.level", act_term=False),
    Datapoint(503, "C_SE_NA_1", "number.limit", scale=0.01),
    Datapoint(504, "C_SE_NB_1", "climate.office", scale=10),
    Datapoint(
        505, "C_SE_NC_1", "input_number.target", service="input_number.set_value"
    ),
    Datapoint(506, "C_SC_NA_1", "light.lamp", service_data={"brightness": 255}),
    Datapoint(507, "C_SC_NA_1", "button.reset"),
    Datapoint(508, "C_SC_NA_1", "switch.unknown_service", service_on="nope.missing"),
    Datapoint(509, "C_SC_NA_1", "switch.broken"),
]


def act(type_id: TypeID, obj: Command | Setpoint) -> bytes:
    return Asdu(type_id, Cot.ACTIVATION, COMMON_ADDRESS, (obj,)).encode()


def con(raw: bytes, *, negative: bool = False) -> bytes:
    return codec.mirror(raw, Cot.ACTIVATION_CON, negative=negative)


def term(raw: bytes) -> bytes:
    return codec.mirror(raw, Cot.ACTIVATION_TERMINATION, negative=False)


@pytest.mark.parametrize(
    ("type_id", "obj", "service", "data"),
    [
        (TypeID.C_SC_NA_1, Command(500, 1), "switch.turn_on", {}),
        (TypeID.C_SC_TA_1, Command(500, 0, time=TIME), "switch.turn_off", {}),
        (TypeID.C_RC_NA_1, Command(502, 2), "input_number.increment", {}),
        (TypeID.C_SE_NA_1, Setpoint(503, 0.5), "number.set_value", {"value": 50.0}),
        (
            TypeID.C_SE_NB_1,
            Setpoint(504, 215),
            "climate.set_temperature",
            {"temperature": 21.5},
        ),
        (
            TypeID.C_SE_NC_1,
            Setpoint(505, 3.25),
            "input_number.set_value",
            {"value": 3.25},
        ),
        (TypeID.C_SC_NA_1, Command(506, 1), "light.turn_on", {"brightness": 255}),
        (TypeID.C_SC_NA_1, Command(507, 1), "button.press", {}),
    ],
)
async def test_command_reaches_service(
    hass: HomeAssistant,
    type_id: TypeID,
    obj: Command | Setpoint,
    service: str,
    data: dict[str, Any],
) -> None:
    domain, name = service.split(".")
    calls = async_mock_service(hass, domain, name)
    async with connected_scada(hass, DATAPOINTS) as (client, _):
        raw = act(type_id, obj)
        client.send(raw)
        assert await client.raw_asdu() == con(raw)
        if obj.ioa != 502:  # 502 has act_term disabled
            assert await client.raw_asdu() == term(raw)
    assert len(calls) == 1
    entity_id = next(dp.entity_id for dp in DATAPOINTS if dp.ioa == obj.ioa)
    assert calls[0].data == {"entity_id": entity_id, **data}


async def test_select_before_operate_double_command(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "cover", "close_cover")
    async with connected_scada(hass, DATAPOINTS) as (client, _):
        execute = act(TypeID.C_DC_NA_1, Command(501, 1))
        client.send(execute)  # execute without select
        assert await client.raw_asdu() == con(execute, negative=True)
        select = act(TypeID.C_DC_NA_1, Command(501, 1, select=True))
        client.send(select)
        assert await client.raw_asdu() == con(select)
        assert calls == []
        client.send(execute)
        assert await client.raw_asdu() == con(execute)
        assert await client.raw_asdu() == term(execute)
    assert len(calls) == 1


async def test_failing_services_give_negative_confirmation(hass: HomeAssistant) -> None:
    async def broken(call: ServiceCall) -> None:
        raise HomeAssistantError("device offline")

    hass.services.async_register("switch", "turn_on", broken)
    async with connected_scada(hass, DATAPOINTS) as (client, hub):
        for ioa in (508, 509):  # unknown service, service raises
            raw = act(TypeID.C_SC_NA_1, Command(ioa, 1))
            client.send(raw)
            assert await client.raw_asdu() == con(raw, negative=True)
        raw = act(TypeID.C_SC_NA_1, Command(999, 1))  # unknown IOA
        client.send(raw)
        assert await client.raw_asdu() == codec.mirror(
            raw, Cot.UNKNOWN_IOA, negative=True
        )
        assert hub.diagnostics()["station"]["commands_failed"] == 2


async def test_return_information_from_service(hass: HomeAssistant) -> None:
    hass.states.async_set("switch.pump", "off")

    async def turn_on(call: ServiceCall) -> None:
        hass.states.async_set("switch.pump", "on")

    hass.services.async_register("switch", "turn_on", turn_on)
    async with connected_scada(hass, DATAPOINTS) as (client, _):
        raw = act(TypeID.C_SC_NA_1, Command(500, 1))
        client.send(raw)
        assert await client.raw_asdu() == con(raw)
        # status point 100 with COT 11 (return information, remote)
        assert await client.raw_asdu() == bytes.fromhex("01 01 0b 00 07 00 64 00 00 01")
        assert await client.raw_asdu() == term(raw)

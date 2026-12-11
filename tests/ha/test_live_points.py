"""Point changes without reload, entity renames and the missing-entity repair."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.iec104.const import DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.hub import Iec104Hub
from custom_components.iec104.iec104proto.asdu import FloatValue, SinglePoint
from custom_components.iec104.iec104proto.types import Cot, TypeID
from custom_components.iec104.issues import missing_issue_id
from custom_components.iec104.store import DatapointStore, async_save_and_apply
from tests.ha.scada import Scada, connected_scada

pytestmark = pytest.mark.usefixtures("socket_enabled")

GI = bytes.fromhex("64 01 06 00 07 00 00 00 00 14")
DOOR = Datapoint(100, "M_SP_NA_1", "binary_sensor.door")


@pytest.fixture
async def scada(hass: HomeAssistant) -> AsyncGenerator[tuple[Scada, Iec104Hub]]:
    hass.states.async_set("binary_sensor.door", "on")
    hass.states.async_set("sensor.power", "12.5")
    async with connected_scada(hass, [DOOR]) as client_hub:
        yield client_hub


def the_entry(hass: HomeAssistant) -> ConfigEntry:
    return hass.config_entries.async_entries(DOMAIN)[0]


async def interrogate(client: Scada) -> list[Any]:
    client.send(GI)
    assert (await client.asdu()).cot == Cot.ACTIVATION_CON
    objects: list[Any] = []
    while (asdu := await client.asdu()).cot != Cot.ACTIVATION_TERMINATION:
        objects += asdu.objects
    return objects


async def test_points_change_without_reconnect(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    client, hub = scada
    entry = the_entry(hass)
    server = hub.server

    await async_save_and_apply(
        hass, entry, [DOOR, Datapoint(300, "M_ME_NC_1", "sensor.power")]
    )
    assert entry.runtime_data is hub
    assert hub.server is server  # no reload
    # Same connection: the new point is part of the next interrogation.
    assert await interrogate(client) == [
        SinglePoint(100, True),
        FloatValue(300, 12.5),
    ]
    # The new point follows its entity.
    hass.states.async_set("sensor.power", "13.5")
    await hass.async_block_till_done()
    asdu = await client.asdu()
    assert (asdu.type_id, asdu.cot) == (TypeID.M_ME_NC_1, Cot.SPONTANEOUS)
    assert asdu.objects == (FloatValue(300, 13.5),)

    # Changing an existing point (inverted) sends its new value at once.
    await async_save_and_apply(
        hass, entry, [Datapoint(100, "M_SP_NA_1", "binary_sensor.door", invert=True)]
    )
    asdu = await client.asdu()
    assert asdu.objects == (SinglePoint(100, False),)
    stored = await DatapointStore(hass, entry.entry_id).async_load()
    assert [dp.ioa for dp in stored] == [100]


async def test_invalid_list_is_not_applied(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    _, hub = scada
    bad = [DOOR, Datapoint(2, "C_SC_NA_1", "switch.pump", feedback_ioa=99)]
    with pytest.raises(ValueError, match="feedback IOA"):
        await async_save_and_apply(hass, the_entry(hass), bad)
    assert hub.all_datapoints == [DOOR]


def registered_lamp(hass: HomeAssistant) -> str:
    """Create a registry entry (before any state exists, to keep its ID)."""
    entity = er.async_get(hass).async_get_or_create(
        "binary_sensor", "test", "lamp-1", suggested_object_id="lamp"
    )
    assert entity.entity_id == "binary_sensor.lamp"
    return entity.entity_id


LAMP = Datapoint(101, "M_SP_NA_1", "binary_sensor.lamp")


async def test_entity_rename_is_followed(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    client, hub = scada
    entry = the_entry(hass)
    registered_lamp(hass)
    await async_save_and_apply(hass, entry, [DOOR, LAMP])
    hass.states.async_set("binary_sensor.lamp", "on")
    await hass.async_block_till_done()
    assert (await client.asdu()).objects == (SinglePoint(101, True),)

    er.async_get(hass).async_update_entity(
        "binary_sensor.lamp", new_entity_id="binary_sensor.hall_lamp"
    )
    await hass.async_block_till_done()
    assert [dp.entity_id for dp in hub.all_datapoints] == [
        "binary_sensor.door",
        "binary_sensor.hall_lamp",
    ]
    stored = await DatapointStore(hass, entry.entry_id).async_load()
    assert stored[1].entity_id == "binary_sensor.hall_lamp"

    # No IV in between; the renamed entity's state drives the point.
    hass.states.async_set("binary_sensor.hall_lamp", "off")
    await hass.async_block_till_done()
    assert (await client.asdu()).objects == (SinglePoint(101, False),)


def repairs_flow_manager(hass: HomeAssistant) -> Any:
    return hass.data["repairs"]["flow_manager"]


async def test_missing_entity_issue_and_repair(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    _, hub = scada
    entry = the_entry(hass)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, missing_issue_id(entry.entry_id)) is None

    await async_save_and_apply(
        hass,
        entry,
        [
            DOOR,
            Datapoint(300, "M_ME_NC_1", "sensor.old_meter"),
            Datapoint(301, "M_ME_NC_1", "sensor.gone"),
        ],
    )
    issue = issues.async_get_issue(DOMAIN, missing_issue_id(entry.entry_id))
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert "sensor.old_meter" in issue.translation_placeholders["entities"]
    assert issue.translation_placeholders["count"] == "2"

    # Repair: re-map one entity, remove the other.
    hass.states.async_set("sensor.new_meter", "7")
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    flow = await manager.async_init(DOMAIN, data={"issue_id": issue.issue_id})
    assert flow["type"] is FlowResultType.FORM
    assert flow["description_placeholders"]["count"] == "2"
    assert "sensor.gone" in flow["description_placeholders"]["entities"]
    assert {str(key) for key in flow["data_schema"].schema} >= {
        "sensor.old_meter",
        "sensor.gone",
    }
    result = await manager.async_configure(
        flow["flow_id"],
        {"sensor.old_meter": "sensor.new_meter", "remove_unreplaced": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [(dp.ioa, dp.entity_id) for dp in hub.all_datapoints] == [
        (100, "binary_sensor.door"),
        (300, "sensor.new_meter"),
    ]
    assert issues.async_get_issue(DOMAIN, missing_issue_id(entry.entry_id)) is None


async def test_repair_flow_when_nothing_is_missing(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    from custom_components.iec104.repairs import (  # noqa: PLC0415
        MissingEntitiesFlow,
        async_create_fix_flow,
    )

    entry = the_entry(hass)
    flow = await async_create_fix_flow(hass, "x", {"entry_id": entry.entry_id})
    assert isinstance(flow, MissingEntitiesFlow)
    flow.hass = hass
    result = await flow.async_step_init()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    gone = await async_create_fix_flow(hass, "x", {"entry_id": "nope"})
    assert isinstance(gone, MissingEntitiesFlow)
    gone.hass = hass
    assert (await gone.async_step_init())["type"] is FlowResultType.ABORT


async def test_removed_registry_entity_raises_issue(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    entry = the_entry(hass)
    registered_lamp(hass)
    await async_save_and_apply(hass, entry, [DOOR, LAMP])
    hass.states.async_set("binary_sensor.lamp", "on")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, missing_issue_id(entry.entry_id)) is None

    er.async_get(hass).async_remove("binary_sensor.lamp")
    await hass.async_block_till_done()
    issue = issues.async_get_issue(DOMAIN, missing_issue_id(entry.entry_id))
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert "binary_sensor.lamp" in issue.translation_placeholders["entities"]

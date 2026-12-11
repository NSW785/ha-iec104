"""Diagnostic entities follow server and station state."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_component import async_update_entity

from custom_components.iec104.const import DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.iec104proto.asdu import Asdu, Command
from custom_components.iec104.iec104proto.types import Cot, TypeID
from tests.ha.scada import COMMON_ADDRESS, connected_scada

pytestmark = pytest.mark.usefixtures("socket_enabled")


async def states(hass: HomeAssistant, entry_id: str) -> dict[str, str]:
    """Refresh all entities of the entry; return state by description key."""
    result: dict[str, str] = {}
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        await async_update_entity(hass, entity.entity_id)
        state = hass.states.get(entity.entity_id)
        assert state is not None
        result[entity.unique_id.removeprefix(f"{entry_id}_")] = state.state
    return result


async def test_rarely_needed_entities_are_disabled(hass: HomeAssistant) -> None:
    async with connected_scada(hass, []):
        entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
        disabled = {
            entity.unique_id.removeprefix(f"{entry_id}_")
            for entity in er.async_entries_for_config_entry(
                er.async_get(hass), entry_id
            )
            if entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        }
    assert disabled == {"i_frames_received", "i_frames_sent", "clock_deviation"}


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_diagnostic_entities(hass: HomeAssistant) -> None:
    points = [Datapoint(1, "C_SC_NA_1", "switch.missing_service", service_on="x.y")]
    async with connected_scada(hass, points) as (client, hub):
        entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
        values = await states(hass, entry_id)
        assert values["connected"] == "on"
        assert values["clients"] == "1"
        assert values["i_frames_sent"] == "1"  # M_EI
        assert values["clock_deviation"] == "unknown"

        raw = Asdu(TypeID.C_SC_NA_1, Cot.ACTIVATION, COMMON_ADDRESS, (Command(1, 1),))
        client.send(raw.encode())
        assert (await client.asdu()).negative  # service x.y does not exist
        values = await states(hass, entry_id)
        assert values["i_frames_received"] == "1"
        assert values["commands"] == "1"
        assert values["commands_failed"] == "1"
        assert values["events_buffered"] == "0"
        assert values["buffer_overflows"] == "0"
        assert values["last_error"] == "command 1 failed: Action x.y not found"
        hub.server.statistics.record_error("newer server error")
        assert (await states(hass, entry_id))["last_error"] == "newer server error"

        client.writer.close()
        await hub.server.stop()  # connection gone, totals keep counting closed ones
        values = await states(hass, entry_id)
        assert values["connected"] == "off"
        assert values["clients"] == "0"
        assert values["i_frames_sent"] == "2"
        assert len(values) == 10

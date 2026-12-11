"""The IEC 60870-5-104 integration.

Home Assistant acts as an IEC 60870-5-104 controlled station (server). The
protocol stack lives in the Home Assistant independent subpackage
``iec104proto``; this module only wires it into Home Assistant.
"""

from __future__ import annotations

from dataclasses import replace

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .const import CONF_COMMON_ADDRESS, DOMAIN
from .datapoints import Datapoint
from .hub import Iec104Hub
from .issues import async_update_missing_issue, missing_issue_id
from .services import async_register_services
from .store import DatapointStore, async_save_and_apply

type Iec104ConfigEntry = ConfigEntry[Iec104Hub]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services."""
    async_register_services(hass)
    return True


async def async_load_datapoints(
    hass: HomeAssistant, entry: Iec104ConfigEntry
) -> list[Datapoint]:
    """Return the stored data points of an entry."""
    return await DatapointStore(hass, entry.entry_id).async_load()


async def async_setup_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Set up IEC 60870-5-104 from a config entry."""
    hub = Iec104Hub(
        hass,
        port=int(entry.data[CONF_PORT]),
        common_address=int(entry.data[CONF_COMMON_ADDRESS]),
        host=entry.options.get(CONF_HOST) or entry.data.get(CONF_HOST) or None,
        datapoints=await async_load_datapoints(hass, entry),
        options=entry.options,
    )
    try:
        await hub.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_listen",
            translation_placeholders={
                "port": str(entry.data[CONF_PORT]),
                "error": str(err),
            },
        ) from err
    entry.runtime_data = hub
    _async_track_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


@callback
def _async_track_entities(hass: HomeAssistant, entry: Iec104ConfigEntry) -> None:
    """Follow entity renames and report mapped entities that disappear."""
    hub = entry.runtime_data

    @callback
    def registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        points = hub.all_datapoints
        if data["action"] == "update" and "old_entity_id" in data:
            old, new = data["old_entity_id"], data["entity_id"]
            if any(dp.entity_id == old for dp in points):
                renamed = [
                    replace(dp, entity_id=new) if dp.entity_id == old else dp
                    for dp in points
                ]
                entry.async_create_task(
                    hass,
                    async_save_and_apply(hass, entry, renamed),
                    f"{DOMAIN} rename {old}",
                )
            return
        removed = [data["entity_id"]] if data["action"] == "remove" else []
        async_update_missing_issue(hass, entry, points, removed)

    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, registry_updated)
    )

    # States of entities from other integrations exist only once HA started.
    @callback
    def started(_: HomeAssistant) -> None:
        async_update_missing_issue(hass, entry, hub.all_datapoints)

    entry.async_on_unload(async_at_started(hass, started))


async def async_unload_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Unload a config entry and stop the server."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    ir.async_delete_issue(hass, DOMAIN, missing_issue_id(entry.entry_id))
    return True


async def async_remove_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> None:
    """Delete the stored data points of a removed entry."""
    await DatapointStore(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(hass, DOMAIN, missing_issue_id(entry.entry_id))

"""The IEC 60870-5-104 integration.

Home Assistant acts as an IEC 60870-5-104 controlled station (server). The
protocol stack lives in the Home Assistant independent subpackage
``iec104proto``; this module only wires it into Home Assistant.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_COMMON_ADDRESS, DOMAIN
from .datapoints import Datapoint
from .hub import Iec104Hub
from .services import async_register_services
from .store import DatapointStore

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
            f"Cannot listen on TCP port {entry.data[CONF_PORT]}: {err}"
        ) from err
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Unload a config entry and stop the server."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> None:
    """Delete the stored data points of a removed entry."""
    await DatapointStore(hass, entry.entry_id).async_remove()

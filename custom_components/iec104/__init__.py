"""The IEC 60870-5-104 integration.

Home Assistant acts as an IEC 60870-5-104 controlled station (server). The
protocol stack lives in the Home Assistant independent subpackage
``iec104proto``; this module only wires it into Home Assistant.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_COMMON_ADDRESS
from .datapoints import Datapoint
from .hub import Iec104Hub

type Iec104ConfigEntry = ConfigEntry[Iec104Hub]


async def async_load_datapoints(
    hass: HomeAssistant, entry: Iec104ConfigEntry
) -> list[Datapoint]:
    """Return the data points of an entry.

    shortcut: always empty until the DatapointStore lands in M5.
    """
    return []


async def async_setup_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Set up IEC 60870-5-104 from a config entry."""
    hub = Iec104Hub(
        hass,
        port=int(entry.data[CONF_PORT]),
        common_address=int(entry.data[CONF_COMMON_ADDRESS]),
        # Optional bind address; exposed in the options flow in M5.
        host=entry.data.get(CONF_HOST) or None,
        datapoints=await async_load_datapoints(hass, entry),
    )
    try:
        await hub.async_start()
    except OSError as err:
        raise ConfigEntryNotReady(
            f"Cannot listen on TCP port {entry.data[CONF_PORT]}: {err}"
        ) from err
    entry.runtime_data = hub
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Unload a config entry and stop the server."""
    await entry.runtime_data.async_stop()
    return True

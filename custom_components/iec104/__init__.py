"""The IEC 60870-5-104 integration.

Home Assistant acts as an IEC 60870-5-104 controlled station (server). The
protocol stack lives in the Home Assistant independent subpackage
``iec104proto``; this module only wires it into Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PORT
from homeassistant.core import HomeAssistant

from .const import CONF_COMMON_ADDRESS


@dataclass(slots=True)
class Iec104RuntimeData:
    """Runtime data stored on the config entry."""

    port: int
    common_address: int


type Iec104ConfigEntry = ConfigEntry[Iec104RuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Set up IEC 60870-5-104 from a config entry."""
    entry.runtime_data = Iec104RuntimeData(
        port=int(entry.data[CONF_PORT]),
        common_address=int(entry.data[CONF_COMMON_ADDRESS]),
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Iec104ConfigEntry) -> bool:
    """Unload a config entry."""
    return True

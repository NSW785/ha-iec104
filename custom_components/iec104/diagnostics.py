"""Diagnostics support for the IEC 60870-5-104 integration."""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from . import Iec104ConfigEntry
from .const import CONF_ALLOWED_CLIENTS
from .iec104proto import __version__ as PROTOCOL_VERSION

# Network addresses of the installation are not shared.
TO_REDACT: set[str] = {CONF_ALLOWED_CLIENTS, CONF_HOST}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: Iec104ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    hub = entry.runtime_data
    points = [*hub.datapoints, *hub.commands.values()]
    return {
        "protocol_version": PROTOCOL_VERSION,
        "entry": {
            "title": entry.title,
            "version": f"{entry.version}.{entry.minor_version}",
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        # Client IP addresses are intentionally not included.
        "server": hub.diagnostics(),
        # Entity IDs are not included; only how many points of each type.
        "datapoints_by_type": dict(Counter(dp.type_id for dp in points)),
    }

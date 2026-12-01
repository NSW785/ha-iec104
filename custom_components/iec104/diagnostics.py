"""Diagnostics support for the IEC 60870-5-104 integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import Iec104ConfigEntry
from .iec104proto import __version__ as PROTOCOL_VERSION

# Client IP whitelists are added in a later milestone and will be redacted.
TO_REDACT: set[str] = {"allowed_clients"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: Iec104ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return {
        "protocol_version": PROTOCOL_VERSION,
        "entry": {
            "title": entry.title,
            "version": f"{entry.version}.{entry.minor_version}",
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        # Client IP addresses are intentionally not included.
        "server": entry.runtime_data.diagnostics(),
    }

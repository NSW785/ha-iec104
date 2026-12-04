"""Base class for the diagnostic entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DOMAIN
from .hub import Iec104Hub
from .iec104proto import __version__


class Iec104Entity(Entity):
    """Diagnostic entity of one server; polls the hub (no I/O)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, hub: Iec104Hub, entry: ConfigEntry, description: EntityDescription
    ) -> None:
        """Create the entity."""
        self.hub = hub
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="ha-iec104",
            model="IEC 60870-5-104 controlled station",
            sw_version=__version__,
        )

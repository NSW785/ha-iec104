"""Binary sensor: is a SCADA connected with data transfer started."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Iec104ConfigEntry
from .entity import Iec104Entity

PARALLEL_UPDATES = 0

CONNECTED = BinarySensorEntityDescription(
    key="connected",
    translation_key="connected",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Iec104ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensor."""
    async_add_entities([Iec104ConnectedSensor(entry.runtime_data, entry, CONNECTED)])


class Iec104ConnectedSensor(Iec104Entity, BinarySensorEntity):
    """On while at least one connection has started data transfer."""

    @property
    def is_on(self) -> bool:
        """Return True if a SCADA is connected (STARTDT)."""
        return self.hub.server.data_transfer_active

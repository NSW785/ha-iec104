"""Diagnostic sensors: connections, frame and event counters, errors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import Iec104ConfigEntry
from .entity import Iec104Entity
from .hub import Iec104Hub

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class Iec104SensorDescription(SensorEntityDescription):
    """Sensor description with a function reading the hub."""

    value_fn: Callable[[Iec104Hub], StateType]


_TOTAL = SensorStateClass.TOTAL_INCREASING
SENSORS = (
    Iec104SensorDescription(
        key="clients",
        translation_key="clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda hub: len(hub.server.connections),
    ),
    Iec104SensorDescription(
        key="i_frames_received",
        translation_key="i_frames_received",
        entity_registry_enabled_default=False,
        state_class=_TOTAL,
        value_fn=lambda hub: hub.server.i_frames[0],
    ),
    Iec104SensorDescription(
        key="i_frames_sent",
        translation_key="i_frames_sent",
        entity_registry_enabled_default=False,
        state_class=_TOTAL,
        value_fn=lambda hub: hub.server.i_frames[1],
    ),
    Iec104SensorDescription(
        key="events_buffered",
        translation_key="events_buffered",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda hub: hub.station.events_buffered,
    ),
    Iec104SensorDescription(
        key="buffer_overflows",
        translation_key="buffer_overflows",
        state_class=_TOTAL,
        value_fn=lambda hub: hub.station.statistics.buffer_overflows,
    ),
    Iec104SensorDescription(
        key="commands",
        translation_key="commands",
        state_class=_TOTAL,
        value_fn=lambda hub: hub.station.statistics.commands,
    ),
    Iec104SensorDescription(
        key="commands_failed",
        translation_key="commands_failed",
        state_class=_TOTAL,
        value_fn=lambda hub: hub.station.statistics.commands_failed,
    ),
    Iec104SensorDescription(
        key="last_error",
        translation_key="last_error",
        value_fn=lambda hub: (hub.last_error or "")[:255] or None,
    ),
    Iec104SensorDescription(
        key="clock_deviation",
        translation_key="clock_deviation",
        entity_registry_enabled_default=False,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda hub: hub.station.statistics.clock_deviation,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Iec104ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the diagnostic sensors."""
    async_add_entities(Iec104Sensor(entry.runtime_data, entry, d) for d in SENSORS)


class Iec104Sensor(Iec104Entity, SensorEntity):
    """A diagnostic value of the hub."""

    entity_description: Iec104SensorDescription

    @property
    def native_value(self) -> StateType:
        """Return the current value."""
        return self.entity_description.value_fn(self.hub)

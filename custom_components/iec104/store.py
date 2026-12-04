"""Persistent data point list per config entry (ADR-004)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .datapoints import Datapoint, datapoint_to_dict, validate_datapoints

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


class DatapointStore:
    """Data points in ``.storage/iec104.<entry_id>.datapoints``."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the store for one config entry."""
        self._store = Store[dict[str, Any]](
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.datapoints"
        )

    async def async_load(self) -> list[Datapoint]:
        """Return the stored points; invalid rows are logged and skipped."""
        data = await self._store.async_load()
        points, errors = validate_datapoints(data["datapoints"] if data else [])
        for error in errors:
            _LOGGER.error("Skipping stored data point: %s", error)
        return points

    async def async_save(self, points: list[Datapoint]) -> None:
        """Replace the stored points, sorted by IOA."""
        rows = [datapoint_to_dict(dp) for dp in sorted(points, key=lambda d: d.ioa)]
        await self._store.async_save({"datapoints": rows})

    async def async_remove(self) -> None:
        """Delete the storage file."""
        await self._store.async_remove()

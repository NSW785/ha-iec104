"""Services: import and export the data point list."""

from __future__ import annotations

from typing import Any

import homeassistant.helpers.config_validation as cv
import probatio as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_PATH,
    ATTR_REPLACE,
    DOMAIN,
    SERVICE_EXPORT,
    SERVICE_IMPORT,
)
from .datapoints import datapoint_to_dict, validate_datapoints
from .mapping_io import MappingError, async_export, async_import
from .store import DatapointStore

_ENTRY_PATH = {vol.Required(ATTR_CONFIG_ENTRY_ID): str, vol.Required(ATTR_PATH): str}
IMPORT_SCHEMA = vol.Schema(
    {**_ENTRY_PATH, vol.Optional(ATTR_REPLACE, default=True): cv.boolean}
)
EXPORT_SCHEMA = vol.Schema(_ENTRY_PATH)


async def async_import_points(
    hass: HomeAssistant, entry: ConfigEntry, path: str, replace: bool
) -> int:
    """Import a file into the entry's store and reload the entry.

    ``replace`` False merges by IOA (imported rows win). Returns the number
    of stored points.

    Raises:
        MappingError: with the validation report; nothing is changed then.

    """
    store = DatapointStore(hass, entry.entry_id)
    points = await async_import(hass, path)
    if not replace:
        merged = {dp.ioa: dp for dp in await store.async_load()}
        merged.update({dp.ioa: dp for dp in points})
        points, errors = validate_datapoints(
            datapoint_to_dict(dp) for dp in merged.values()
        )
        if errors:
            raise MappingError(errors)
    await store.async_save(points)
    hass.config_entries.async_schedule_reload(entry.entry_id)
    return len(points)


def _entry(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    entry = hass.config_entries.async_get_entry(call.data[ATTR_CONFIG_ENTRY_ID])
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            f"{call.data[ATTR_CONFIG_ENTRY_ID]} is no IEC 104 config entry"
        )
    return entry


def async_register_services(hass: HomeAssistant) -> None:
    """Register the integration's services."""

    async def import_points(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        try:
            count = await async_import_points(
                hass, entry, call.data[ATTR_PATH], call.data[ATTR_REPLACE]
            )
        except MappingError as err:
            raise ServiceValidationError(
                f"Import failed, nothing changed ({len(err.errors)} errors): {err}"
            ) from err
        return {"datapoints": count}

    async def export_points(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        points = await DatapointStore(hass, entry.entry_id).async_load()
        try:
            file = await async_export(hass, call.data[ATTR_PATH], points)
        except MappingError as err:
            raise ServiceValidationError(f"Export failed: {err}") from err
        result: dict[str, Any] = {"path": str(file), "datapoints": len(points)}
        return result

    hass.services.async_register(
        DOMAIN,
        SERVICE_IMPORT,
        import_points,
        schema=IMPORT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT,
        export_points,
        schema=EXPORT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

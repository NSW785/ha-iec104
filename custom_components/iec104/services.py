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
from .mapping_io import MappingError, async_export, async_import, plan_import
from .store import DatapointStore, async_save_and_apply

_ENTRY_PATH = {vol.Required(ATTR_CONFIG_ENTRY_ID): str, vol.Required(ATTR_PATH): str}
IMPORT_SCHEMA = vol.Schema(
    {**_ENTRY_PATH, vol.Optional(ATTR_REPLACE, default=True): cv.boolean}
)
EXPORT_SCHEMA = vol.Schema(_ENTRY_PATH)


async def async_import_points(
    hass: HomeAssistant, entry: ConfigEntry, path: str, replace: bool
) -> int:
    """Import a file into the entry's store and apply it without a reload.

    ``replace`` False merges by IOA (imported rows win). Returns the number
    of stored points.

    Raises:
        MappingError: with the validation report; nothing is changed then.

    """
    imported = await async_import(hass, path)
    current = await DatapointStore(hass, entry.entry_id).async_load()
    plan = plan_import(current, imported, replace=replace)
    await async_save_and_apply(hass, entry, plan.points)
    return len(plan.points)


def _entry(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    entry = hass.config_entries.async_get_entry(call.data[ATTR_CONFIG_ENTRY_ID])
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
            translation_placeholders={"entry_id": call.data[ATTR_CONFIG_ENTRY_ID]},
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
                translation_domain=DOMAIN,
                translation_key="import_failed",
                translation_placeholders={
                    "count": str(len(err.errors)),
                    "errors": str(err),
                },
            ) from err
        return {"datapoints": count}

    async def export_points(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call)
        points = await DatapointStore(hass, entry.entry_id).async_load()
        try:
            file = await async_export(hass, call.data[ATTR_PATH], points)
        except MappingError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="export_failed",
                translation_placeholders={"error": str(err)},
            ) from err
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

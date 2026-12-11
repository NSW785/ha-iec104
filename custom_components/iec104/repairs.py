"""Repair flows: re-map or remove data points of missing entities."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import probatio as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import selector

from .issues import (
    MAX_LISTED,
    async_missing_entities,
    async_update_missing_issue,
    missing_placeholders,
)
from .store import DatapointStore, async_save_and_apply

CONF_REMOVE_UNREPLACED = "remove_unreplaced"


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the fix flow for an issue of this integration."""
    return MissingEntitiesFlow(str((data or {}).get("entry_id", "")))


class MissingEntitiesFlow(RepairsFlow):
    """Pick a replacement entity per missing entity, or remove its points."""

    def __init__(self, entry_id: str) -> None:
        """Remember the config entry the issue belongs to."""
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Start with the form."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Show one entity picker per missing entity (at most 20 at a time)."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_removed")
        points = await DatapointStore(self.hass, entry.entry_id).async_load()
        all_missing = async_missing_entities(self.hass, points)
        missing = all_missing[:MAX_LISTED]
        if not missing:
            async_update_missing_issue(self.hass, entry, points)
            return self.async_create_entry(data={})
        if user_input is not None:
            mapping = {old: user_input[old] for old in missing if user_input.get(old)}
            drop = (
                set(missing) - set(mapping)
                if user_input[CONF_REMOVE_UNREPLACED]
                else set()
            )
            updated = [
                replace(dp, entity_id=mapping[dp.entity_id])
                if dp.entity_id in mapping
                else dp
                for dp in points
                if dp.entity_id not in drop
            ]
            await async_save_and_apply(self.hass, entry, updated)
            return self.async_create_entry(data={})
        schema: dict[Any, Any] = {
            vol.Optional(old): selector.EntitySelector() for old in missing
        }
        schema[vol.Required(CONF_REMOVE_UNREPLACED, default=False)] = (
            selector.BooleanSelector()
        )
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(schema),
            description_placeholders=missing_placeholders(
                entry.title, points, all_missing
            ),
        )

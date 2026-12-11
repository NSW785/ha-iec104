"""Repair issues: data points that refer to entities which no longer exist."""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .datapoints import Datapoint

ISSUE_MISSING_ENTITIES = "missing_entities"
MAX_LISTED = 20


def missing_issue_id(entry_id: str) -> str:
    """Return the issue id of an entry's missing-entities issue."""
    return f"{ISSUE_MISSING_ENTITIES}_{entry_id}"


@callback
def async_missing_entities(
    hass: HomeAssistant,
    points: Iterable[Datapoint],
    removed: Iterable[str] = (),
) -> list[str]:
    """Return mapped entity IDs that exist neither in the registry nor as state.

    ``removed`` are entities just removed from the registry whose state may
    still exist for a moment.
    """
    registry = er.async_get(hass)
    gone = set(removed)
    return sorted(
        {
            dp.entity_id
            for dp in points
            if registry.async_get(dp.entity_id) is None
            and (dp.entity_id in gone or hass.states.get(dp.entity_id) is None)
        }
    )


def missing_placeholders(
    title: str, points: Iterable[Datapoint], missing: list[str]
) -> dict[str, str]:
    """Return the placeholders shared by the issue and its fix flow."""
    listed = [f"- `{entity}`" for entity in missing[:MAX_LISTED]]
    if len(missing) > MAX_LISTED:
        listed.append(f"- … (+{len(missing) - MAX_LISTED})")
    return {
        "title": title,
        "count": str(sum(dp.entity_id in missing for dp in points)),
        "entities": "\n".join(listed),
    }


@callback
def async_update_missing_issue(
    hass: HomeAssistant,
    entry: ConfigEntry,
    points: Iterable[Datapoint],
    removed: Iterable[str] = (),
) -> list[str]:
    """Create, update or delete the issue; return the missing entities."""
    points = list(points)
    missing = async_missing_entities(hass, points, removed)
    issue_id = missing_issue_id(entry.entry_id)
    if not missing:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return missing
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_MISSING_ENTITIES,
        translation_placeholders=missing_placeholders(entry.title, points, missing),
        data={"entry_id": entry.entry_id},
    )
    return missing

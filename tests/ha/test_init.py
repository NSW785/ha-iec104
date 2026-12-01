"""Tests for setting up and unloading the integration."""

from __future__ import annotations

from typing import cast

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PORT
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.diagnostics import async_get_config_entry_diagnostics


def _state(entry: MockConfigEntry) -> ConfigEntryState:
    """Return the current state (avoids mypy's literal narrowing)."""
    return cast(ConfigEntryState, entry.state)


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="port_2404",
        title="IEC 104 server :2404 (CA 1)",
        data={CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1},
    )


async def test_setup_and_unload(hass: HomeAssistant) -> None:
    """The integration loads in Home Assistant and unloads cleanly."""
    entry = _entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(entry) is ConfigEntryState.LOADED
    assert entry.runtime_data.port == 2404
    assert entry.runtime_data.common_address == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(entry) is ConfigEntryState.NOT_LOADED


async def test_diagnostics(hass: HomeAssistant) -> None:
    """Diagnostics contain the entry data and the protocol version."""
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"] == {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1}
    assert diag["protocol_version"]

"""Tests for setting up and unloading the integration."""

from __future__ import annotations

import asyncio
from typing import cast
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.diagnostics import async_get_config_entry_diagnostics
from custom_components.iec104.hub import Iec104Hub

STARTDT_ACT = bytes.fromhex("680407000000")
STARTDT_CON = bytes.fromhex("68040b000000")
# I-frame N(S)=0 N(R)=0 with M_EI_NA_1, COT 4, CA 1, COI 0 (local power on)
END_OF_INIT = bytes.fromhex("680e00000000 46010400010000000000")


def _state(entry: MockConfigEntry) -> ConfigEntryState:
    """Return the current state (avoids mypy's literal narrowing)."""
    return cast(ConfigEntryState, entry.state)


def _serving(hub: Iec104Hub) -> bool:
    """Return whether the server listens (avoids mypy's narrowing)."""
    return hub.server.is_serving


def _entry(port: int = 0) -> MockConfigEntry:
    # Port 0 lets the OS pick a free port; the config flow never allows it.
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"port_{port}",
        title=f"IEC 104 server :{port} (CA 1)",
        data={CONF_PORT: port, CONF_COMMON_ADDRESS: 1, CONF_HOST: "127.0.0.1"},
    )


@pytest.mark.usefixtures("socket_enabled")
async def test_setup_starts_server_and_unload_stops_it(hass: HomeAssistant) -> None:
    """The server accepts STARTDT after setup and is gone after unload."""
    entry = _entry()
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(entry) is ConfigEntryState.LOADED
    hub: Iec104Hub = entry.runtime_data
    assert _serving(hub)

    reader, writer = await asyncio.open_connection("127.0.0.1", hub.server.port)
    writer.write(STARTDT_ACT)
    assert await asyncio.wait_for(reader.readexactly(6), 5) == STARTDT_CON
    assert await asyncio.wait_for(reader.readexactly(16), 5) == END_OF_INIT

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(entry) is ConfigEntryState.NOT_LOADED
    assert not _serving(hub)
    # The server closed our connection.
    assert await asyncio.wait_for(reader.read(), 5) == b""
    writer.close()
    await writer.wait_closed()


async def test_setup_retries_when_port_unavailable(hass: HomeAssistant) -> None:
    """A port that cannot be bound leads to a setup retry."""
    entry = _entry(2404)
    entry.add_to_hass(hass)
    with patch.object(Iec104Hub, "async_start", side_effect=OSError("in use")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert _state(entry) is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("socket_enabled")
async def test_diagnostics(hass: HomeAssistant) -> None:
    """Diagnostics contain entry data, protocol version and server state."""
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"] == {
        CONF_PORT: 0,
        CONF_COMMON_ADDRESS: 1,
        CONF_HOST: "**REDACTED**",
    }
    assert diag["datapoints_by_type"] == {}
    assert diag["protocol_version"]
    assert diag["server"]["serving"] is True
    assert diag["server"]["groups"] == {"default": {"connections": []}}
    assert diag["server"]["station"]["datapoints"] == 0

    assert await hass.config_entries.async_unload(entry.entry_id)

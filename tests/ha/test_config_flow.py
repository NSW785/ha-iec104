"""Tests for the IEC 60870-5-104 config flow."""

from __future__ import annotations

import socket
from collections.abc import Generator
from typing import cast
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.config_flow import Iec104ConfigFlow
from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN

PROBE = "custom_components.iec104.config_flow.probe_listen"


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[None]:
    """Do not start the real server when the flow creates an entry."""
    with patch("custom_components.iec104.async_setup_entry", return_value=True):
        yield


@pytest.fixture(autouse=True)
def probe() -> Generator[MagicMock]:
    """The port check does not open real sockets here (tests/unit does)."""
    with patch(PROBE) as mock:
        yield mock


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    """A valid port and CA create an entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 7}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 7}
    assert result["result"].unique_id == "port_2404"


async def test_user_flow_rejects_out_of_range_values(hass: HomeAssistant) -> None:
    """Out-of-range values are reported as field errors."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    # Bypass the selector range by calling the step directly.
    flow = cast(
        Iec104ConfigFlow,
        hass.config_entries.flow._progress[result["flow_id"]],
    )
    result = await flow.async_step_user({CONF_PORT: 0, CONF_COMMON_ADDRESS: 65535})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_PORT: "invalid_port",
        CONF_COMMON_ADDRESS: "invalid_common_address",
    }


async def test_user_flow_aborts_on_duplicate_port(hass: HomeAssistant) -> None:
    """Only one entry per TCP port is allowed."""
    MockConfigEntry(
        domain=DOMAIN,
        unique_id="port_2404",
        data={CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1},
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 2}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_flow_reports_port_in_use(
    hass: HomeAssistant, probe: MagicMock
) -> None:
    """The port must be free before the entry is created."""
    probe.side_effect = OSError(98, "Address in use")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1}
    )
    assert result["errors"] == {CONF_PORT: "port_in_use"}
    probe.assert_called_once_with(None, 2404)
    probe.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2405, CONF_COMMON_ADDRESS: 1}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure(hass: HomeAssistant, probe: MagicMock) -> None:
    """Port, CA and bind address can be changed; the title follows."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="port_2404",
        title="IEC 104 server :2404 (CA 1)",
        data={CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1, CONF_HOST: "127.0.0.1"},
        options={"k": 12},
    )
    entry.add_to_hass(hass)
    MockConfigEntry(
        domain=DOMAIN, unique_id="port_2410", data={CONF_PORT: 2410}
    ).add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    # Unchanged port and host: no port check (the server holds the port).
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 3, CONF_HOST: "127.0.0.1"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    probe.assert_not_called()
    assert entry.title == "IEC 104 server :2404 (CA 3)"
    assert entry.data == {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 3}
    assert entry.options == {"k": 12, CONF_HOST: "127.0.0.1"}

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2410, CONF_COMMON_ADDRESS: 3}
    )
    assert result["reason"] == "already_configured"

    # Only the bind address changes: it is resolved, not bound.
    result = await entry.start_reconfigure_flow(hass)
    with patch("socket.getaddrinfo", side_effect=socket.gaierror("unknown")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PORT: 2404, CONF_COMMON_ADDRESS: 3, CONF_HOST: "nowhere"},
        )
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    probe.assert_not_called()

    hass.config_entries.async_update_entry(entry, title="Substation A")
    result = await entry.start_reconfigure_flow(hass)
    probe.side_effect = socket.gaierror("unknown host")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PORT: 2420, CONF_COMMON_ADDRESS: 3, CONF_HOST: "nowhere"},
    )
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    probe.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PORT: 2420, CONF_COMMON_ADDRESS: 3, CONF_HOST: ""}
    )
    assert result["reason"] == "reconfigure_successful"
    probe.assert_called_with(None, 2420)
    assert entry.title == "Substation A"  # renamed by the user: kept
    assert entry.unique_id == "port_2420"
    assert entry.options == {"k": 12}

"""Tests for the IEC 60870-5-104 config flow."""

from __future__ import annotations

from collections.abc import Generator
from typing import cast
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.config_flow import Iec104ConfigFlow
from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[None]:
    """Do not start the real server when the flow creates an entry."""
    with patch("custom_components.iec104.async_setup_entry", return_value=True):
        yield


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

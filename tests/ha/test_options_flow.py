"""Options flow: connection settings and data point management."""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import homeassistant.helpers.config_validation as cv
import probatio
import pytest
from homeassistant.const import CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.store import DatapointStore

SETTINGS = {
    "k": 12.0,
    "w": 8.0,
    "t1": 15,
    "t2": 10,
    "t3": 20,
    "allowed_clients": "10.0.0.0/8, 192.168.1.5",
    "max_connections": 2.0,
    "local_time": False,
    "send_end_of_init": True,
    "apply_clock_offset": False,
    "reject_qualifier": False,
    "select_timeout": 10,
}
POINTS = [
    Datapoint(1, "M_SP_NA_1", "binary_sensor.door"),
    Datapoint(2, "C_SC_NA_1", "switch.pump", feedback_ioa=1),
]


@pytest.fixture(autouse=True)
def no_setup() -> Generator[None]:
    """The flow is tested without starting a server."""
    with patch("custom_components.iec104.async_setup_entry", return_value=True):
        yield


@pytest.fixture
async def entry(hass: HomeAssistant, tmp_path: Path) -> MockConfigEntry:
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_PORT: 2404, CONF_COMMON_ADDRESS: 1}
    )
    entry.add_to_hass(hass)
    return entry


def serializable(result: Any) -> Any:
    """Fail like the HA frontend API would if the form cannot be sent as JSON."""
    if result.get("data_schema") is not None:
        json.dumps(
            probatio.to_field_list(
                result["data_schema"], custom_serializer=cv.custom_serializer
            )
        )
    return result


async def configure(hass: HomeAssistant, flow_id: str, data: dict[str, Any]) -> Any:
    return serializable(
        await hass.config_entries.options.async_configure(flow_id, data)
    )


async def step(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    menu: str,
    data: dict[str, Any] | None = None,
) -> Any:
    result = serializable(await hass.config_entries.options.async_init(entry.entry_id))
    assert result["type"] is FlowResultType.MENU
    result = await configure(hass, result["flow_id"], {"next_step_id": menu})
    if data is not None:
        result = await configure(hass, result["flow_id"], data)
    return result


async def stored(hass: HomeAssistant, entry: MockConfigEntry) -> list[Datapoint]:
    return await DatapointStore(hass, entry.entry_id).async_load()


async def test_settings(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await step(hass, entry, "settings")
    assert result["type"] is FlowResultType.FORM
    result = await configure(hass, result["flow_id"], SETTINGS | {"t2": 15})
    assert result["errors"] == {"base": "invalid_apci"}
    result = await configure(
        hass, result["flow_id"], SETTINGS | {"allowed_clients": "10.0.0.300"}
    )
    assert result["errors"] == {"allowed_clients": "invalid_clients"}
    result = await configure(hass, result["flow_id"], SETTINGS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["k"] == 12
    assert isinstance(entry.options["k"], int)
    assert isinstance(entry.options["max_connections"], int)


async def test_add_monitoring_and_command_points(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await step(hass, entry, "add_point", {"type_id": "m_me_nc_1"})
    assert result["step_id"] == "point"
    fields = {str(key) for key in result["data_schema"].schema}
    assert {"deadband_abs", "cyclic_s", "scale"} <= fields
    assert "service_on" not in fields
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 10, "entity_id": "sensor.power", "scale": 0.001, "attribute": ""},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    result = await step(hass, entry, "add_point", {"type_id": "c_sc_na_1"})
    fields = {str(key) for key in result["data_schema"].schema}
    assert {"service_on", "select_before_operate", "feedback_ioa"} <= fields
    assert "scale" not in fields
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 10, "entity_id": "switch.pump", "act_term": True},
    )
    assert result["errors"] == {"ioa": "duplicate_ioa"}
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 11, "entity_id": "switch.pump", "service_on": "bad service"},
    )
    assert result["errors"] == {"base": "invalid_point"}
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 11, "entity_id": "switch.pump", "feedback_ioa": 99},
    )
    assert result["errors"] == {"base": "invalid_point"}
    assert "feedback_ioa 99" in str(result["description_placeholders"])
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 11, "entity_id": "switch.pump", "service_data": {"x": 1}},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == [
        Datapoint(10, "M_ME_NC_1", "sensor.power", scale=0.001),
        Datapoint(11, "C_SC_NA_1", "switch.pump", service_data={"x": 1}),
    ]


async def test_edit_and_delete(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    for menu in ("edit_point", "delete_point"):
        assert (await step(hass, entry, menu))["reason"] == "no_points"
    await DatapointStore(hass, entry.entry_id).async_save(POINTS)

    result = await step(hass, entry, "edit_point", {"ioa": "2"})
    assert result["step_id"] == "point"
    result = await configure(
        hass,
        result["flow_id"],
        {"ioa": 2, "entity_id": "switch.pump2", "feedback_ioa": 1, "act_term": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (await stored(hass, entry))[1] == Datapoint(
        2, "C_SC_NA_1", "switch.pump2", feedback_ioa=1, act_term=False
    )

    # Point 1 is the feedback point of 2 and cannot be deleted alone.
    result = await step(hass, entry, "delete_point", {"ioa": ["1"]})
    assert result["errors"] == {"base": "invalid_point"}
    result = await configure(hass, result["flow_id"], {"ioa": ["1", "2"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == []


async def test_import_and_export(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    await DatapointStore(hass, entry.entry_id).async_save(POINTS)
    result = await step(hass, entry, "export_points", {"path": "../x.yaml"})
    assert result["errors"] == {"base": "export_failed"}
    result = await configure(hass, result["flow_id"], {"path": "export.yaml"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "export_done"
    assert result["description_placeholders"] == {
        "path": str(tmp_path / "export.yaml"),
        "count": "2",
    }

    (tmp_path / "bad.yaml").write_text("- {ioa: 1}", encoding="utf-8")
    result = await step(
        hass, entry, "import_points", {"path": "bad.yaml", "replace": True}
    )
    assert result["errors"] == {"base": "import_failed"}
    assert "row 1" in str(result["description_placeholders"])

    await DatapointStore(hass, entry.entry_id).async_save([])
    result = await configure(
        hass, result["flow_id"], {"path": "export.yaml", "replace": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == POINTS

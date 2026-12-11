"""Options flow: entity wizard, data point pages and settings."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import homeassistant.helpers.config_validation as cv
import probatio
import pytest
from homeassistant.const import CONF_PORT, EntityCategory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.store import DatapointStore
from custom_components.iec104.wizard import NO_VALUE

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
UPLOAD_ID = "0b4e7d4a-6f3c-4a8e-9d1b-2c5f8e7a9b10"
MISSING_ID = "5d2c1b0a-9e8f-4d7c-8b6a-5f4e3d2c1b0a"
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


@pytest.fixture
def states(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.door", "off", {"friendly_name": "Door"})
    hass.states.async_set("switch.pump", "on", {"friendly_name": "Pump"})
    hass.states.async_set("cover.gate", "closed", {"friendly_name": "Gate"})
    hass.states.async_set("sensor.text", "hello", {"friendly_name": "Text"})
    hass.states.async_set("input_number.limit", "3", {"friendly_name": "Limit"})

    async def handler(call: ServiceCall) -> None:
        """Do nothing."""

    for name in ("turn_on", "turn_off"):
        hass.services.async_register("switch", name, handler)


def serializable(result: Any) -> Any:
    """Fail like the HA frontend API would if the form cannot be sent as JSON."""
    if result.get("data_schema") is not None:
        json.dumps(
            probatio.to_field_list(
                result["data_schema"], custom_serializer=cv.custom_serializer
            )
        )
    return result


def form_values(result: Any) -> dict[str, Any]:
    """Return what the frontend would submit unchanged (suggested values)."""

    def walk(schema: probatio.Schema) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in schema.schema.items():
            name = str(key)
            if isinstance(value, section):
                out[name] = walk(value.schema)
                continue
            description = getattr(key, "description", None) or {}
            if "suggested_value" in description:
                out[name] = description["suggested_value"]
            elif callable(key.default):
                out[name] = key.default()
        return out

    return walk(result["data_schema"])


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


async def test_menu_overview(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await DatapointStore(hass, entry.entry_id).async_save(POINTS)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"] == {
        "count": "2",
        "monitoring": "1",
        "commands": "1",
        "range": f"1{NO_VALUE}2",
    }
    assert "add_entities" in result["menu_options"]


async def test_settings_keep_address_options(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        entry, options={"ioa_start_status": 500, "host": "10.0.0.1"}
    )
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
    assert entry.options["ioa_start_status"] == 500  # kept
    assert "host" not in entry.options  # cleared in the form


async def test_address_settings(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await step(hass, entry, "addresses")
    assert form_values(result) == {
        "ioa_start_status": 1,
        "ioa_start_measured": 10001,
        "ioa_start_command": 20001,
        "ioa_start_setpoint": 30001,
        "measured_format": "m_me_nc_1",
        "default_timestamp": True,
    }
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        result = await configure(
            hass,
            result["flow_id"],
            form_values(result)
            | {"ioa_start_status": 101.0, "measured_format": "m_me_nb_1"},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    reload.assert_not_called()
    assert entry.options["ioa_start_status"] == 101
    assert entry.options["measured_format"] == "M_ME_NB_1"


@pytest.mark.usefixtures("states")
async def test_add_entities_preview_and_apply(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await step(hass, entry, "add_entities", {})
    assert result["errors"] == {"base": "no_entities"}
    result = await configure(hass, result["flow_id"], {"entities": ["sensor.text"]})
    assert result["errors"] == {"base": "nothing_to_add"}
    result = await configure(
        hass,
        result["flow_id"],
        {
            "entities": [
                "binary_sensor.door",
                "switch.pump",
                "cover.gate",
                "sensor.text",
            ]
        },
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "add_preview"
    placeholders = result["description_placeholders"]
    assert placeholders["count"] == "5"
    assert (
        "| Pump | `switch.pump` | Single point (M_SP_NA_1) | 2 |"
        in (placeholders["table"])
    )
    assert "not numeric" in placeholders["table"]

    result = await configure(hass, result["flow_id"], {"next_step_id": "add_apply"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [
        (dp.ioa, dp.type_id, dp.entity_id, dp.feedback_ioa)
        for dp in (await stored(hass, entry))
    ] == [
        (1, "M_SP_NA_1", "binary_sensor.door", None),
        (2, "M_SP_NA_1", "switch.pump", None),
        (3, "M_DP_NA_1", "cover.gate", None),
        (20001, "C_SC_NA_1", "switch.pump", 2),
        (20002, "C_DC_NA_1", "cover.gate", 3),
    ]

    # Mapped entities are excluded from the selector next time.
    result = await step(hass, entry, "add_entities")
    entities = next(
        value
        for key, value in result["data_schema"].schema.items()
        if str(key) == "entities"
    )
    assert "switch.pump" in entities.config["exclude_entities"]


async def test_add_entities_by_device_and_area(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "plc")}, name="PLC"
    )
    entities = er.async_get(hass)
    entities.async_get_or_create(
        "switch", "test", "relay", device_id=device.id, suggested_object_id="relay"
    )
    entities.async_get_or_create(
        "sensor",
        "test",
        "rssi",
        device_id=device.id,
        suggested_object_id="rssi",
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    area = ar.async_get(hass).async_create("Plant")
    lamp = entities.async_get_or_create(
        "light", "test", "lamp", suggested_object_id="lamp"
    )
    entities.async_update_entity(lamp.entity_id, area_id=area.id)

    result = await step(
        hass, entry, "add_entities", {"devices": [device.id], "areas": [area.id]}
    )
    assert result["step_id"] == "add_preview"
    table = result["description_placeholders"]["table"]
    assert "`switch.relay`" in table
    assert "`light.lamp`" in table
    assert "rssi" not in table  # diagnostic entity


@pytest.mark.usefixtures("states")
async def test_adjust_pages_follow_changed_ioa(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await step(hass, entry, "add_entities", {"entities": ["switch.pump"]})
    result = await configure(hass, result["flow_id"], {"next_step_id": "add_adjust"})
    assert result["step_id"] == "point"
    assert result["description_placeholders"]["number"] == "1"
    assert result["description_placeholders"]["total"] == "2"
    values = form_values(result)
    assert values["type_id"] == "m_sp_na_1"
    assert values["timestamp"] is True
    assert set(values) >= {"ioa", "advanced"}
    result = await configure(hass, result["flow_id"], values | {"ioa": 7})

    # The command page offers and preselects the moved status point.
    values = form_values(result)
    assert values["feedback_ioa"] == "7"
    assert values["ioa"] == 20001
    assert result["last_step"] is True
    services = values["services"]
    result = await configure(
        hass,
        result["flow_id"],
        values | {"services": services | {"service_on": "nope"}},
    )
    assert result["errors"] == {"base": "unknown_service"}
    result = await configure(hass, result["flow_id"], values | {"ioa": 7})
    assert result["errors"] == {"base": "duplicate_ioa"}
    result = await configure(
        hass,
        result["flow_id"],
        values
        | {
            "type_id": "c_dc_na_1",
            "services": services | {"service_on": "turn_on"},
            "execution": values["execution"] | {"select_before_operate": True},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == [
        Datapoint(7, "M_SP_NA_1", "switch.pump", timestamp=True),
        Datapoint(
            20001,
            "C_DC_NA_1",
            "switch.pump",
            feedback_ioa=7,
            service_on="turn_on",
            select_before_operate=True,
        ),
    ]


async def test_edit_entity_moves_feedback_of_other_points(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    assert (await step(hass, entry, "edit_entity"))["reason"] == "no_points"
    hidden = Datapoint(3, "M_SP_NA_1", "binary_sensor.old", scale=2.0)
    await DatapointStore(hass, entry.entry_id).async_save([*POINTS, hidden])

    result = await step(hass, entry, "edit_entity", {})
    assert result["errors"] == {"base": "nothing_selected"}
    result = await configure(hass, result["flow_id"], {"entity": "binary_sensor.door"})
    assert result["step_id"] == "point"
    values = form_values(result)
    result = await configure(hass, result["flow_id"], values | {"ioa": 5})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [(dp.ioa, dp.feedback_ioa) for dp in await stored(hass, entry)] == [
        (2, 5),
        (3, None),
        (5, None),
    ]

    # A single point (its entity may be gone); hidden fields are kept.
    result = await step(hass, entry, "edit_entity", {"point": "3"})
    values = form_values(result)
    result = await configure(
        hass,
        result["flow_id"],
        values | {"advanced": {"entity_id": "binary_sensor.new"}},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    points = {dp.ioa: dp for dp in await stored(hass, entry)}
    assert points[3] == Datapoint(3, "M_SP_NA_1", "binary_sensor.new", scale=2.0)


async def test_remove_entities_and_points(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    assert (await step(hass, entry, "remove_entities"))["reason"] == "no_points"
    await DatapointStore(hass, entry.entry_id).async_save(POINTS)
    result = await step(hass, entry, "remove_entities", {})
    assert result["errors"] == {"base": "nothing_selected"}
    result = await configure(
        hass, result["flow_id"], {"entities": ["binary_sensor.door"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == [Datapoint(2, "C_SC_NA_1", "switch.pump")]

    result = await step(hass, entry, "remove_entities", {"points": ["2"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == []


@pytest.mark.usefixtures("states")
async def test_add_single_point(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await step(
        hass,
        entry,
        "add_point",
        {"entity": "input_number.limit", "type_id": "c_rc_na_1"},
    )
    assert result["step_id"] == "point"
    values = form_values(result)
    assert values["ioa"] == 20001
    assert "feedback_ioa" not in values
    result = await configure(hass, result["flow_id"], values)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert await stored(hass, entry) == [
        Datapoint(20001, "C_RC_NA_1", "input_number.limit")
    ]


@pytest.mark.usefixtures("states")
async def test_invalid_page_values(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await step(
        hass, entry, "add_point", {"entity": "sensor.text", "type_id": "m_me_nc_1"}
    )
    values = form_values(result)
    result = await configure(
        hass,
        result["flow_id"],
        values | {"scaling": values["scaling"] | {"scale": 0}},
    )
    assert result["errors"] == {"base": "invalid_point"}
    result = await configure(hass, result["flow_id"], values | {"type_id": "m_me_nb_1"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (await stored(hass, entry))[0].type_id == "M_ME_NB_1"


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

    result = await step(hass, entry, "import_points", {"replace": True})
    assert result["errors"] == {"base": "one_source"}
    (tmp_path / "bad.yaml").write_text("- {ioa: 1}", encoding="utf-8")
    result = await configure(
        hass, result["flow_id"], {"path": "bad.yaml", "replace": True}
    )
    assert result["errors"] == {"base": "import_failed"}
    assert "row 1" in str(result["description_placeholders"])

    # Preview: the export minus the door, plus a new point.
    (tmp_path / "new.yaml").write_text(
        "datapoints:\n"
        "  - {ioa: 2, type_id: C_SC_NA_1, entity_id: switch.pump}\n"
        "  - {ioa: 9, type_id: M_SP_NA_1, entity_id: binary_sensor.window}\n",
        encoding="utf-8",
    )
    result = await configure(
        hass, result["flow_id"], {"path": "new.yaml", "replace": True}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "import_preview"
    placeholders = result["description_placeholders"]
    assert (
        placeholders["added"],
        placeholders["changed"],
        placeholders["removed"],
        placeholders["total"],
    ) == ("1", "1", "1", "2")
    assert "`binary_sensor.window`" in placeholders["details"]
    assert await stored(hass, entry) == POINTS  # nothing stored yet
    result = await configure(hass, result["flow_id"], {"next_step_id": "import_apply"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [dp.ioa for dp in await stored(hass, entry)] == [2, 9]


async def test_import_upload_merge(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    await DatapointStore(hass, entry.entry_id).async_save(POINTS)
    upload = tmp_path / "upload" / "points.csv"
    upload.parent.mkdir()
    upload.write_text(
        "ioa,type_id,entity_id\n9,M_SP_NA_1,binary_sensor.window\n",
        encoding="utf-8",
    )

    @contextmanager
    def uploaded(hass: HomeAssistant, file_id: str) -> Generator[Path]:
        assert file_id == UPLOAD_ID
        yield upload

    with patch("custom_components.iec104.mapping_io.process_uploaded_file", uploaded):
        result = await step(
            hass, entry, "import_points", {"file": UPLOAD_ID, "replace": False}
        )
    assert result["step_id"] == "import_preview"
    assert result["description_placeholders"]["removed"] == "0"
    result = await configure(hass, result["flow_id"], {"next_step_id": "import_apply"})
    assert [dp.ioa for dp in await stored(hass, entry)] == [1, 2, 9]

    result = await step(
        hass, entry, "import_points", {"file": MISSING_ID, "replace": True}
    )
    assert result["errors"] == {"base": "import_failed"}


async def test_list_points(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hass.states.async_set("switch.pump", "on")
    await DatapointStore(hass, entry.entry_id).async_save(
        [*POINTS, Datapoint(3, "M_ME_NC_1", "switch.pump", attribute="power")]
    )
    result = await step(hass, entry, "list_points")
    assert result["type"] is FlowResultType.MENU
    placeholders = result["description_placeholders"]
    assert (placeholders["shown"], placeholders["count"]) == ("3", "3")
    rows = placeholders["table"].splitlines()
    assert rows[0].startswith("| 1 | Single point (M_SP_NA_1) | `binary_sensor.door`")
    assert "\u26a0" in rows[0]  # entity missing
    assert "\u21a9 1" in rows[1]  # return information to IOA 1
    assert "@power" in rows[2]
    result = await configure(hass, result["flow_id"], {"next_step_id": "init"})
    assert result["step_id"] == "init"

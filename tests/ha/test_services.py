"""Import/export services and loading the stored points on setup."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.hub import Iec104Hub
from custom_components.iec104.store import DatapointStore

pytestmark = pytest.mark.usefixtures("socket_enabled")

YAML = """datapoints:
  - ioa: 1
    type_id: M_SP_NA_1
    entity_id: binary_sensor.door
  - ioa: 2
    type_id: C_SC_NA_1
    entity_id: switch.pump
    feedback_ioa: 1
"""


@pytest.fixture
async def entry(hass: HomeAssistant, tmp_path: Path) -> AsyncGenerator[MockConfigEntry]:
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_PORT: 0, CONF_COMMON_ADDRESS: 1, CONF_HOST: "127.0.0.1"},
        options={"k": 6, "w": 4, "allowed_clients": "127.0.0.1", "local_time": True},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)


def hub(entry: MockConfigEntry) -> Iec104Hub:
    result: Iec104Hub = entry.runtime_data
    return result


async def test_import_applies_without_reload_and_export(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    running = hub(entry)
    assert running.server.config.apci.k == 6  # options reach the server
    assert str(hub(entry).station.config.timezone) == hass.config.time_zone
    (tmp_path / "points.yaml").write_text(YAML, encoding="utf-8")
    response = await hass.services.async_call(
        DOMAIN,
        "import_datapoints",
        {"config_entry_id": entry.entry_id, "path": "points.yaml"},
        blocking=True,
        return_response=True,
    )
    assert response == {"datapoints": 2}
    await hass.async_block_till_done()
    assert hub(entry) is running  # applied at runtime, no reload
    assert [dp.ioa for dp in hub(entry).datapoints] == [1]
    assert list(hub(entry).commands) == [2]

    response = await hass.services.async_call(
        DOMAIN,
        "export_datapoints",
        {"config_entry_id": entry.entry_id, "path": "out/points.csv"},
        blocking=True,
        return_response=True,
    )
    assert response == {"path": str(tmp_path / "out" / "points.csv"), "datapoints": 2}
    assert (
        (tmp_path / "out" / "points.csv")
        .read_text()
        .splitlines()[1]
        .startswith("1,M_SP_NA_1,binary_sensor.door")
    )


async def test_merge_import(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    await DatapointStore(hass, entry.entry_id).async_save(
        [
            Datapoint(1, "M_SP_NA_1", "binary_sensor.old"),
            Datapoint(9, "M_SP_NA_1", "a.b"),
        ]
    )
    (tmp_path / "points.yaml").write_text(YAML, encoding="utf-8")
    await hass.services.async_call(
        DOMAIN,
        "import_datapoints",
        {"config_entry_id": entry.entry_id, "path": "points.yaml", "replace": False},
        blocking=True,
    )
    stored = await DatapointStore(hass, entry.entry_id).async_load()
    assert [(dp.ioa, dp.entity_id) for dp in stored] == [
        (1, "binary_sensor.door"),
        (2, "switch.pump"),
        (9, "a.b"),
    ]


async def test_merge_conflict_and_errors_change_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    store = DatapointStore(hass, entry.entry_id)
    await store.async_save([Datapoint(1, "C_SC_NA_1", "switch.x")])
    # Valid on its own, but the merged list has a command as feedback point.
    (tmp_path / "fb.yaml").write_text(
        "- {ioa: 3, type_id: C_SC_NA_1, entity_id: switch.y, feedback_ioa: 1}",
        encoding="utf-8",
    )
    (tmp_path / "bad.yaml").write_text("- {ioa: 1}", encoding="utf-8")
    for path, replace in (("fb.yaml", False), ("bad.yaml", True)):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(
                DOMAIN,
                "import_datapoints",
                {"config_entry_id": entry.entry_id, "path": path, "replace": replace},
                blocking=True,
            )
        assert err.value.translation_key == "import_failed"
        assert err.value.translation_placeholders is not None
        assert err.value.translation_placeholders["count"] == "1"
    assert [dp.ioa for dp in await store.async_load()] == [1]


async def test_service_errors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "export_datapoints",
            {"config_entry_id": "nope", "path": "x.yaml"},
            blocking=True,
        )
    assert err.value.translation_key == "entry_not_found"
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "export_datapoints",
            {"config_entry_id": entry.entry_id, "path": "x.json"},
            blocking=True,
        )
    assert err.value.translation_key == "export_failed"
    assert "unsupported file type" in str(err.value.translation_placeholders)


async def test_remove_entry_deletes_store(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    await DatapointStore(hass, entry.entry_id).async_save(
        [Datapoint(1, "M_SP_NA_1", "a.b")]
    )
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert await DatapointStore(hass, entry.entry_id).async_load() == []

"""Data point validation, YAML/CSV round trips and the store."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.iec104.datapoints import (
    Datapoint,
    datapoint_to_dict,
    parse_datapoint,
    validate_datapoints,
)
from custom_components.iec104.mapping_io import (
    MappingError,
    async_export,
    async_import,
    dumps,
    loads,
)
from custom_components.iec104.store import DatapointStore


def big_list(count: int = 5000) -> list[Datapoint]:
    """Mixed list: 4 monitoring points, then 1 command with feedback, repeated."""
    points: list[Datapoint] = []
    for ioa in range(1, count + 1):
        match ioa % 5:
            case 1:
                dp = Datapoint(ioa, "M_SP_NA_1", f"binary_sensor.s{ioa}", invert=True)
            case 2:
                dp = Datapoint(ioa, "M_DP_NA_1", f"cover.c{ioa}", timestamp=True)
            case 3:
                dp = Datapoint(
                    ioa,
                    "M_ME_NC_1",
                    f"sensor.p{ioa}",
                    scale=0.001,
                    deadband_pct=2.5,
                    range_min=-10,
                    range_max=10,
                    cyclic_s=60,
                )
            case 4:
                dp = Datapoint(
                    ioa, "M_ME_NB_1", f"climate.t{ioa}", attribute="current_temperature"
                )
            case _:
                dp = Datapoint(
                    ioa,
                    "C_SC_NA_1",
                    f"switch.w{ioa}",
                    feedback_ioa=ioa - 4,
                    select_before_operate=True,
                    service_on="script.on",
                    service_data={"speed": 2, "name": "Pumpe ä"},
                )
        points.append(dp)
    return points


@pytest.mark.parametrize("fmt", ["yaml", "csv"])
def test_round_trip_5000_points(fmt: str) -> None:
    points = big_list()
    rows = loads(dumps(points, fmt), fmt)
    parsed, errors = validate_datapoints(rows)
    assert errors == []
    assert parsed == points


async def test_file_round_trip_and_path_checks(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    hass.config.config_dir = str(tmp_path)
    points = big_list(50)
    file = await async_export(hass, "iec104/points.csv", points)
    assert file == tmp_path / "iec104" / "points.csv"
    assert await async_import(hass, "iec104/points.csv") == points

    for path, message in [
        ("../outside.yaml", "outside"),
        ("points.txt", "unsupported"),
        ("missing.yaml", "cannot read"),
    ]:
        with pytest.raises(MappingError, match=message):
            await async_import(hass, path)
    with pytest.raises(MappingError, match="outside"):
        await async_export(hass, "/etc/points.yaml", points)


async def test_import_reports_every_bad_row(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "bad.csv").write_text(
        "ioa,type_id,entity_id,deadband_abs,feedback_ioa,service_data\n"
        "1,M_SP_NA_1,binary_sensor.a,,,\n"
        "2,M_XX_NA_1,sensor.b,,,\n"
        "1,M_SP_NA_1,binary_sensor.c,,,\n"
        "4,M_SP_NA_1,binary_sensor.d,0.5,,\n"
        "5,C_SC_NA_1,switch.e,,99,\n"
        "6,C_SC_NA_1,switch.f,,,{not json}\n"
        "0,M_SP_NA_1,binary_sensor.g,,,\n",
        encoding="utf-8",
    )
    with pytest.raises(MappingError) as info:
        await async_import(hass, "bad.csv")
    errors = info.value.errors
    assert len(errors) == 6
    assert errors[0].startswith("row 2 (IOA 2)")
    assert "duplicate IOA" in errors[1]
    assert "measured" in errors[2]
    assert "dict" in errors[3]
    assert errors[4].startswith("row 7 (IOA 0)")
    assert "feedback_ioa 99" in errors[5]


@pytest.mark.parametrize("text", ["datapoints: 5", "[1, 2]", "datapoints: [a, b]", "{"])
def test_invalid_yaml_structure(text: str) -> None:
    with pytest.raises(MappingError):
        loads(text, "yaml")


def test_yaml_plain_list_is_accepted() -> None:
    assert loads("- ioa: 1", "yaml") == [{"ioa": 1}]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({"ioa": 1, "type_id": "M_SP_NA_1"}, "entity_id"),
        ({"ioa": 1, "type_id": "M_SP_NA_1", "entity_id": "x"}, "entity ID"),
        (
            {"ioa": 1, "type_id": "M_ME_NC_1", "entity_id": "sensor.x", "scale": 0},
            "scale",
        ),
        (
            {
                "ioa": 1,
                "type_id": "C_SC_NA_1",
                "entity_id": "switch.x",
                "service_on": "a b",
            },
            "service_on",
        ),
        ({"ioa": 1, "type_id": "M_SP_NA_1", "entity_id": "sensor.x", "foo": 1}, "foo"),
        (
            {
                "ioa": 1,
                "type_id": "M_ME_NC_1",
                "entity_id": "sensor.x",
                "deadband_pct": 1,
            },
            "range",
        ),
    ],
)
def test_parse_datapoint_rejects(row: dict[str, Any], message: str) -> None:
    with pytest.raises(Exception, match=message):
        parse_datapoint(row)


def test_to_dict_keeps_only_non_defaults() -> None:
    dp = Datapoint(7, "C_SE_NC_1", "number.x", act_term=False, scale=2)
    assert datapoint_to_dict(dp) == {
        "ioa": 7,
        "type_id": "C_SE_NC_1",
        "entity_id": "number.x",
        "scale": 2,
        "act_term": False,
    }


async def test_store_skips_invalid_rows(hass: HomeAssistant) -> None:
    store = DatapointStore(hass, "entry1")
    assert await store.async_load() == []
    points = big_list(10)
    await store.async_save(list(reversed(points)))
    assert await store.async_load() == points  # sorted by IOA
    await store._store.async_save(
        {"datapoints": [{"ioa": 1, "type_id": "nope", "entity_id": "a.b"}]}
    )
    assert await store.async_load() == []
    await store.async_remove()

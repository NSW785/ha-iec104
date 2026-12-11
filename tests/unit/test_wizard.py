"""Automatic data point proposals and IOA allocation (no running HA needed)."""

from __future__ import annotations

import pytest

from custom_components.iec104.datapoints import Datapoint, validate_datapoints
from custom_components.iec104.wizard import (
    NO_VALUE,
    AddressSettings,
    Category,
    EntityInfo,
    IoaAllocator,
    SkipReason,
    category,
    datapoint_rows,
    is_numeric,
    md_escape,
    propose,
    remove_points,
)

DEFAULT = AddressSettings()


def rows(entity: EntityInfo, **kwargs: object) -> list[tuple[int, str, str | None]]:
    proposals, _ = propose([entity], DEFAULT, **kwargs)  # type: ignore[arg-type]
    return [(dp.ioa, dp.type_id, dp.attribute) for dp in proposals[0].points]


@pytest.mark.parametrize(
    ("entity", "expected"),
    [
        (EntityInfo("binary_sensor.door", "Door"), [(1, "M_SP_NA_1", None)]),
        (EntityInfo("person.anna", "Anna"), [(1, "M_SP_NA_1", None)]),
        (
            EntityInfo("switch.pump", "Pump"),
            [(1, "M_SP_NA_1", None), (20001, "C_SC_NA_1", None)],
        ),
        (
            EntityInfo("cover.gate", "Gate"),
            [(1, "M_DP_NA_1", None), (20001, "C_DC_NA_1", None)],
        ),
        (EntityInfo("button.reset", "Reset"), [(20001, "C_SC_NA_1", None)]),
        (EntityInfo("sensor.power", "Power", "12.5"), [(10001, "M_ME_NC_1", None)]),
        (
            EntityInfo("input_number.limit", "Limit", "3"),
            [(10001, "M_ME_NC_1", None), (30001, "C_SE_NC_1", None)],
        ),
        (
            EntityInfo("climate.office", "Office", "heat"),
            [
                (10001, "M_ME_NC_1", "current_temperature"),
                (10002, "M_ME_NC_1", "temperature"),
                (30001, "C_SE_NC_1", None),
            ],
        ),
    ],
)
def test_mapping_table(entity: EntityInfo, expected: list[object]) -> None:
    assert rows(entity) == expected


def test_commands_are_linked_to_their_status_point() -> None:
    proposals, _ = propose(
        [EntityInfo("switch.pump", "Pump"), EntityInfo("climate.office", "Office")],
        DEFAULT,
    )
    pump, office = (p.points for p in proposals)
    assert pump[1].feedback_ioa == pump[0].ioa
    assert office[2].feedback_ioa == office[1].ioa  # target temperature
    assert all(dp.timestamp for dp in pump + office if not dp.is_command)
    # The proposal is a valid point list.
    valid, errors = validate_datapoints(
        {"ioa": dp.ioa, "type_id": dp.type_id, "entity_id": dp.entity_id}
        | ({"feedback_ioa": dp.feedback_ioa} if dp.feedback_ioa else {})
        for dp in pump + office
    )
    assert not errors
    assert len(valid) == 5


def test_skipped_entities() -> None:
    proposals, _ = propose(
        [
            EntityInfo("sensor.text", "Text", "hello"),
            EntityInfo("lock.front", "Front door"),
            EntityInfo("binary_sensor.door", "Door"),
        ],
        DEFAULT,
        [Datapoint(1, "M_SP_NA_1", "binary_sensor.door")],
    )
    assert [p.skipped for p in proposals] == [
        SkipReason.NOT_NUMERIC,
        SkipReason.UNSUPPORTED,
        SkipReason.MAPPED,
    ]
    assert all(not p.points for p in proposals)


def test_same_entity_twice_is_proposed_once() -> None:
    door = EntityInfo("binary_sensor.door", "Door")
    proposals, _ = propose([door, door], DEFAULT)
    assert [p.skipped for p in proposals] == [None, SkipReason.MAPPED]


@pytest.mark.parametrize(
    ("state", "attributes", "numeric"),
    [
        ("1.5", {}, True),
        ("nan", {}, False),
        ("on", {}, False),
        ("unavailable", {"unit_of_measurement": "W"}, True),
        (None, {"state_class": "measurement"}, True),
        (None, {}, False),
    ],
)
def test_is_numeric(
    state: str | None, attributes: dict[str, str], numeric: bool
) -> None:
    assert is_numeric(EntityInfo("sensor.x", "X", state, attributes)) is numeric


def test_light_brightness_is_optional_and_needs_dimming() -> None:
    dimmable = EntityInfo(
        "light.hall", "Hall", "on", {"supported_color_modes": ["brightness"]}
    )
    plain = EntityInfo("light.desk", "Desk", "on", {"supported_color_modes": ["onoff"]})
    assert len(rows(dimmable)) == 2
    assert len(rows(plain, brightness=True)) == 2
    proposals, _ = propose([dimmable], DEFAULT, brightness=True)
    points = proposals[0].points
    assert [(dp.ioa, dp.type_id, dp.attribute) for dp in points] == [
        (1, "M_SP_NA_1", None),
        (20001, "C_SC_NA_1", None),
        (10001, "M_ME_NC_1", "brightness"),
        (30001, "C_SE_NC_1", None),
    ]
    level, setpoint = points[2], points[3]
    assert level.scale == pytest.approx(100 / 255)
    assert (setpoint.service, setpoint.value_key) == ("turn_on", "brightness_pct")
    assert setpoint.feedback_ioa == level.ioa


def test_settings_change_format_ranges_and_timestamp() -> None:
    settings = AddressSettings.from_options(
        {
            "ioa_start_status": 100,
            "ioa_start_measured": 200,
            "ioa_start_command": 300,
            "ioa_start_setpoint": 400,
            "measured_format": "M_ME_NB_1",
            "default_timestamp": False,
        }
    )
    proposals, _ = propose([EntityInfo("number.level", "Level", "4")], settings)
    level, setpoint = proposals[0].points
    assert (level.ioa, level.type_id, level.timestamp) == (200, "M_ME_NB_1", False)
    assert (setpoint.ioa, setpoint.type_id) == (400, "C_SE_NB_1")
    assert AddressSettings.from_options({}) == DEFAULT


def test_allocator_skips_used_and_reports_overflow() -> None:
    settings = AddressSettings(start_status=1, start_measured=3)
    alloc = IoaAllocator(settings, [1])
    assert alloc.next(Category.STATUS) == 2
    assert alloc.next(Category.STATUS) == 3  # range 1..2 is full
    assert alloc.next(Category.MEASURED) == 4
    assert alloc.overflow == {3}
    # The highest range has no upper limit.
    top = IoaAllocator(DEFAULT, [30001])
    assert top.next(Category.SETPOINT) == 30002
    assert not top.overflow


def test_category() -> None:
    assert category("C_RC_NA_1") is Category.COMMAND
    with pytest.raises(ValueError, match="unknown type"):
        category("M_IT_NA_1")


def test_remove_points_drops_dangling_feedback() -> None:
    points = [
        Datapoint(1, "M_SP_NA_1", "switch.a"),
        Datapoint(2, "M_SP_NA_1", "switch.b"),
        Datapoint(20001, "C_SC_NA_1", "switch.b", feedback_ioa=1),
    ]
    left = remove_points(points, entities=["switch.a"])
    assert [(dp.ioa, dp.feedback_ioa) for dp in left] == [(2, None), (20001, None)]
    assert [dp.ioa for dp in remove_points(points, ioas=[2])] == [1, 20001]


def test_datapoint_rows_and_escape() -> None:
    door = EntityInfo("binary_sensor.door", "Door | main")
    proposals, overflow = propose(
        [door, EntityInfo("lock.x", "Lock")],
        AddressSettings(start_measured=2),
        [Datapoint(1, "M_SP_NA_1", "a.b")],
    )
    names = {"m_sp_na_1": "Single point"}
    skips = {"unsupported": "not supported"}
    assert datapoint_rows(proposals, names, skips, overflow) == [
        "| Door \\| main | `binary_sensor.door` | Single point | 2 ⚠️ |",
        f"| Lock | `lock.x` | {NO_VALUE} | not supported |",
    ]
    assert md_escape("a\nb") == "a b"

"""Import preview: differences between stored and imported points."""

from __future__ import annotations

import pytest

from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.mapping_io import MappingError, parse, plan_import

DOOR = Datapoint(1, "M_SP_NA_1", "binary_sensor.door")
PUMP = Datapoint(2, "M_SP_NA_1", "switch.pump")
CMD = Datapoint(20001, "C_SC_NA_1", "switch.pump", feedback_ioa=2)


def test_replace_lists_added_changed_removed() -> None:
    plan = plan_import(
        [DOOR, PUMP],
        [Datapoint(1, "M_SP_NA_1", "binary_sensor.door", invert=True), CMD, PUMP],
        replace=True,
    )
    assert [dp.ioa for dp in plan.points] == [1, 2, 20001]
    assert [dp.ioa for dp in plan.added] == [20001]
    assert [dp.ioa for dp in plan.changed] == [1]
    assert plan.removed == []

    plan = plan_import([DOOR, PUMP], [DOOR], replace=True)
    assert plan.removed == [PUMP]
    assert plan.points == [DOOR]


def test_merge_keeps_other_points_and_validates() -> None:
    plan = plan_import([DOOR, PUMP], [CMD], replace=False)
    assert plan.points == [DOOR, PUMP, CMD]
    assert plan.added == [CMD]
    assert plan.removed == []
    # The merged list must be valid as a whole.
    with pytest.raises(MappingError, match="feedback_ioa 2"):
        plan_import([DOOR], [CMD], replace=False)


def test_parse() -> None:
    text = (
        "datapoints:\n  - {ioa: 1, type_id: M_SP_NA_1, entity_id: binary_sensor.door}\n"
    )
    assert parse(text, "yaml") == [DOOR]
    with pytest.raises(MappingError, match="row 1"):
        parse("ioa,type_id\n1,M_SP_NA_1\n", "csv")

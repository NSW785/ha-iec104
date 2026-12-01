"""Tests for entity state -> IEC value conversion."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import State

from custom_components.iec104.converters import state_to_iec
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.iec104proto.types import (
    GOOD,
    DoublePointValue,
    Quality,
)

SP = Datapoint(1, "M_SP_NA_1", "binary_sensor.x")
DP = Datapoint(2, "M_DP_NA_1", "cover.x")
ME = Datapoint(3, "M_ME_NC_1", "sensor.x", scale=0.001, offset=1)
ON, OFF = DoublePointValue.ON, DoublePointValue.OFF


def st(value: str, **attrs: Any) -> State:
    return State("sensor.x", value, attrs)


@pytest.mark.parametrize(
    ("dp", "state", "expected"),
    [
        (SP, None, (None, Quality.IV)),
        (SP, st("unavailable"), (None, Quality.IV)),
        (SP, st("unknown"), (None, Quality.NT)),
        (SP, st("on"), (True, GOOD)),
        (SP, st("closed"), (False, GOOD)),
        (SP, st("banana"), (None, Quality.IV)),
        (Datapoint(1, "M_SP_NA_1", "x", invert=True), st("on"), (False, GOOD)),
        (DP, st("open"), (ON, GOOD)),
        (DP, st("closed"), (OFF, GOOD)),
        (DP, st("opening"), (DoublePointValue.INTERMEDIATE, GOOD)),
        (DP, st("jammed"), (DoublePointValue.INDETERMINATE, Quality.IV)),
        (Datapoint(2, "M_DP_NA_1", "x", invert=True), st("open"), (OFF, GOOD)),
        (
            Datapoint(2, "M_DP_NA_1", "x", invert=True),
            st("closing"),
            (DoublePointValue.INTERMEDIATE, GOOD),
        ),
        (ME, st("2500"), (3.5, GOOD)),
        (ME, st("abc"), (None, Quality.IV)),
        (ME, st("nan"), (None, Quality.IV)),
        (ME, st("unknown"), (None, Quality.NT)),
    ],
)
def test_state_conversion(
    dp: Datapoint, state: State | None, expected: tuple[object, Quality]
) -> None:
    assert state_to_iec(dp, state) == expected


def test_attribute_conversion() -> None:
    dp = Datapoint(4, "M_ME_NB_1", "climate.x", attribute="current_temperature")
    assert state_to_iec(dp, st("heat", current_temperature=21.5)) == (21.5, GOOD)
    assert state_to_iec(dp, st("heat")) == (None, Quality.IV)
    assert state_to_iec(dp, st("heat", current_temperature=None)) == (None, Quality.IV)
    assert state_to_iec(dp, st("unavailable", current_temperature=1)) == (
        None,
        Quality.IV,
    )
    sp = Datapoint(5, "M_SP_NA_1", "light.x", attribute="flag")
    assert state_to_iec(sp, st("on", flag=True)) == (True, GOOD)


def test_invalid_datapoint() -> None:
    with pytest.raises(KeyError):
        _ = Datapoint(1, "M_XX_NA_1", "x").type
    with pytest.raises(ValueError, match="measured"):
        Datapoint(1, "M_SP_NA_1", "x", cyclic_s=5).point_config()

"""Entity state -> IEC value and quality (DECISIONS.md ADR-006 #21, #22)."""

from __future__ import annotations

import math
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State

from .datapoints import Datapoint
from .iec104proto.station import PointValue
from .iec104proto.types import GOOD, MEASURED_TYPES, DoublePointValue, Quality, TypeID

_ON = frozenset({"on", "open", "home", "true", "1"})
_OFF = frozenset({"off", "closed", "not_home", "false", "0"})
_DOUBLE = {
    "on": DoublePointValue.ON,
    "open": DoublePointValue.ON,
    "off": DoublePointValue.OFF,
    "closed": DoublePointValue.OFF,
    "opening": DoublePointValue.INTERMEDIATE,
    "closing": DoublePointValue.INTERMEDIATE,
}
_SWAP = {
    DoublePointValue.ON: DoublePointValue.OFF,
    DoublePointValue.OFF: DoublePointValue.ON,
}

type Converted = tuple[PointValue | None, Quality]


def state_to_iec(dp: Datapoint, state: State | None) -> Converted:  # noqa: PLR0911
    """Convert a state; value None means "keep the previous value".

    Missing entity or ``unavailable`` -> IV, ``unknown`` -> NT, a value
    that cannot be converted -> IV.
    """
    if state is None or state.state == STATE_UNAVAILABLE:
        return None, Quality.IV
    raw: Any = state.state
    if dp.attribute is not None:
        if dp.attribute not in state.attributes:
            return None, Quality.IV
        raw = state.attributes[dp.attribute]
    elif raw == STATE_UNKNOWN:
        return None, Quality.NT
    if raw is None:
        return None, Quality.IV
    type_id = dp.type
    if type_id in MEASURED_TYPES:
        return _measured(dp, raw)
    text = str(raw).lower()
    if type_id is TypeID.M_SP_NA_1:
        if text not in _ON | _OFF:
            return None, Quality.IV
        return (text in _ON) != dp.invert, GOOD
    double = _DOUBLE.get(text)
    if double is None:
        return DoublePointValue.INDETERMINATE, Quality.IV
    return (_SWAP.get(double, double) if dp.invert else double), GOOD


def _measured(dp: Datapoint, raw: Any) -> Converted:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, Quality.IV
    if not math.isfinite(value):
        return None, Quality.IV
    return value * dp.scale + dp.offset, GOOD

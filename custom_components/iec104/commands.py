"""IEC command or setpoint -> Home Assistant service call."""

from __future__ import annotations

from typing import Any

from .datapoints import Datapoint
from .iec104proto.station import CommandRequest
from .iec104proto.types import SETPOINT_TYPES, TypeID

# Domain -> (service for ON, service for OFF); default turn_on / turn_off.
_SWITCH: dict[str, tuple[str | None, str | None]] = {
    "cover": ("open_cover", "close_cover"),
    "valve": ("open_valve", "close_valve"),
    "button": ("press", None),
    "input_button": ("press", None),
    "scene": ("turn_on", None),
    "script": ("turn_on", None),
}
# Regulating step: domain -> (HIGHER, LOWER); no default for other domains.
_STEP: dict[str, tuple[str | None, str | None]] = {
    "input_number": ("increment", "decrement"),
    "counter": ("increment", "decrement"),
}
_SETPOINT = {
    "number": "set_value",
    "input_number": "set_value",
    "climate": "set_temperature",
    "water_heater": "set_temperature",
}
_TEMPERATURE_DOMAINS = frozenset({"climate", "water_heater"})


def service_call(
    dp: Datapoint, request: CommandRequest
) -> tuple[str, str, dict[str, Any]]:
    """Return domain, service and service data (without target) for a command.

    Raises:
        ValueError: if no service is configured or known for the domain.
        ZeroDivisionError: for a setpoint with scale 0.

    """
    domain = dp.entity_id.split(".", 1)[0]
    data = dict(dp.service_data)
    if dp.type in SETPOINT_TYPES:
        key = dp.value_key or (
            "temperature" if domain in _TEMPERATURE_DOMAINS else "value"
        )
        data[key] = (float(request.value) - dp.offset) / dp.scale
        name = dp.service or _SETPOINT.get(domain)
    else:
        # C_SC: True = ON; C_DC/C_RC: 2 = ON/HIGHER, 1 = OFF/LOWER.
        on = (request.value is True or request.value == 2) != dp.invert
        table = _STEP if dp.type is TypeID.C_RC_NA_1 else _SWITCH
        fallback = (None, None) if table is _STEP else ("turn_on", "turn_off")
        default_on, default_off = table.get(domain, fallback)
        name = (dp.service_on or default_on) if on else (dp.service_off or default_off)
    if not name:
        raise ValueError(f"no service for {dp.type_id} on {dp.entity_id}")
    if "." in name:
        domain, name = name.split(".", 1)
    return domain, name, data

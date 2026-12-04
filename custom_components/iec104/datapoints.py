"""Data point model of the integration and its validation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import MISSING, dataclass, field, fields
from typing import Any

import homeassistant.helpers.config_validation as cv
import probatio as vol

from .iec104proto.asdu import MAX_IOA
from .iec104proto.station import CommandConfig, PointConfig
from .iec104proto.types import COMMAND_TIME_TAGGED, TIME_TAGGED, TypeID

MONITOR_TYPES = [t.name for t in TIME_TAGGED]
COMMAND_TYPES = [t.name for t in COMMAND_TIME_TAGGED]


@dataclass(frozen=True, slots=True)
class Datapoint:
    """One entity mapped to an IOA, monitored (``M_*``) or commanded (``C_*``).

    ``type_id`` is the name of the type without time tag, e.g.
    ``"M_ME_NC_1"`` or ``"C_SE_NC_1"``. Monitoring: transmitted value =
    ``HA value * scale + offset``; setpoints use the inverse.
    Commands call ``service_on`` (ON, HIGHER) or ``service_off`` (OFF,
    LOWER), setpoints ``service`` ("domain.service" or just "service" of
    the entity's domain); empty means the default for the domain.
    """

    ioa: int
    type_id: str
    entity_id: str
    attribute: str | None = None
    timestamp: bool = False
    deadband_abs: float = 0.0
    deadband_pct: float = 0.0
    range_min: float = 0.0
    range_max: float = 0.0
    scale: float = 1.0
    offset: float = 0.0
    invert: bool = False
    cyclic_s: float = 0.0
    select_before_operate: bool = False
    act_term: bool = True
    feedback_ioa: int | None = None
    service_on: str | None = None
    service_off: str | None = None
    service: str | None = None
    service_data: dict[str, Any] = field(default_factory=dict)
    value_key: str | None = None  # setpoint: key of the value in service data

    @property
    def is_command(self) -> bool:
        """Return True for command and setpoint points."""
        return self.type_id.startswith("C_")

    @property
    def type(self) -> TypeID:
        """Return the type identification."""
        return TypeID[self.type_id]

    def point_config(self) -> PointConfig:
        """Return the protocol-level point (raises ValueError if invalid)."""
        return PointConfig(
            ioa=self.ioa,
            type_id=self.type,
            timestamp=self.timestamp,
            deadband_abs=self.deadband_abs,
            deadband_pct=self.deadband_pct,
            range_min=self.range_min,
            range_max=self.range_max,
            cyclic_s=self.cyclic_s,
        )

    def command_config(self) -> CommandConfig:
        """Return the protocol-level command point (raises ValueError)."""
        return CommandConfig(
            ioa=self.ioa,
            type_id=self.type,
            select_before_operate=self.select_before_operate,
            act_term=self.act_term,
            feedback_ioa=self.feedback_ioa,
        )


_IOA = vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_IOA))
_NON_NEGATIVE = vol.All(vol.Coerce(float), vol.Range(min=0))
_SERVICE = vol.Maybe(vol.All(str, vol.Match(r"^([a-z0-9_]+\.)?[a-z0-9_]+$")))

DATAPOINT_SCHEMA = vol.Schema(
    {
        vol.Required("ioa"): _IOA,
        vol.Required("type_id"): vol.In(MONITOR_TYPES + COMMAND_TYPES),
        vol.Required("entity_id"): cv.entity_id,
        vol.Optional("attribute"): vol.Maybe(str),
        vol.Optional("timestamp"): cv.boolean,
        vol.Optional("deadband_abs"): _NON_NEGATIVE,
        vol.Optional("deadband_pct"): _NON_NEGATIVE,
        vol.Optional("range_min"): vol.Coerce(float),
        vol.Optional("range_max"): vol.Coerce(float),
        vol.Optional("scale"): vol.All(vol.Coerce(float), vol.NotIn([0.0])),
        vol.Optional("offset"): vol.Coerce(float),
        vol.Optional("invert"): cv.boolean,
        vol.Optional("cyclic_s"): _NON_NEGATIVE,
        vol.Optional("select_before_operate"): cv.boolean,
        vol.Optional("act_term"): cv.boolean,
        vol.Optional("feedback_ioa"): vol.Maybe(_IOA),
        vol.Optional("service_on"): _SERVICE,
        vol.Optional("service_off"): _SERVICE,
        vol.Optional("service"): _SERVICE,
        vol.Optional("service_data"): dict,
        vol.Optional("value_key"): vol.Maybe(str),
    },
    extra=vol.PREVENT_EXTRA,
)


def parse_datapoint(row: Mapping[str, Any]) -> Datapoint:
    """Validate one row and return the data point.

    Raises:
        vol.Invalid: if a field is missing or invalid.
        ValueError: if the combination of fields is invalid.

    """
    dp = Datapoint(**DATAPOINT_SCHEMA(dict(row)))
    if dp.is_command:
        dp.command_config()
    else:
        dp.point_config()
    return dp


def validate_datapoints(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[list[Datapoint], list[str]]:
    """Validate a list; return the valid points and one error text per problem.

    Row numbers in the errors start at 1. Besides per-row errors, IOAs must
    be unique and ``feedback_ioa`` must name a monitoring point of the list.
    """
    points: list[Datapoint] = []
    errors: list[str] = []
    seen: set[int] = set()
    for number, row in enumerate(rows, start=1):
        try:
            dp = parse_datapoint(row)
        except (vol.Invalid, ValueError, TypeError) as err:
            errors.append(f"row {number} (IOA {row.get('ioa', '?')}): {err}")
            continue
        if dp.ioa in seen:
            errors.append(f"row {number} (IOA {dp.ioa}): duplicate IOA")
            continue
        seen.add(dp.ioa)
        points.append(dp)
    monitored = {dp.ioa for dp in points if not dp.is_command}
    valid: list[Datapoint] = []
    for dp in points:
        if dp.feedback_ioa is not None and dp.feedback_ioa not in monitored:
            errors.append(
                f"IOA {dp.ioa}: feedback_ioa {dp.feedback_ioa} is no monitoring point"
            )
        else:
            valid.append(dp)
    return valid, errors


DEFAULTS = {
    f.name: f.default
    for f in fields(Datapoint)
    if f.default is not MISSING  # ioa, type_id, entity_id have none
}


def datapoint_to_dict(dp: Datapoint) -> dict[str, Any]:
    """Return the fields that differ from the defaults (ioa, type, entity first)."""
    out: dict[str, Any] = {}
    for f in fields(Datapoint):
        value = getattr(dp, f.name)
        if f.name in ("ioa", "type_id", "entity_id") or (
            value != DEFAULTS.get(f.name, {})
        ):
            out[f.name] = dict(value) if f.name == "service_data" else value
    return out

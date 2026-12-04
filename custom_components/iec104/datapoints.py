"""Data point model of the integration.

Schema validation and storage follow in M5.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .iec104proto.station import CommandConfig, PointConfig
from .iec104proto.types import TypeID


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

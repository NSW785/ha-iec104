"""Data point model of the integration (monitoring direction).

Command fields, schema validation and storage follow in M4/M5.
"""

from __future__ import annotations

from dataclasses import dataclass

from .iec104proto.station import PointConfig
from .iec104proto.types import TypeID


@dataclass(frozen=True, slots=True)
class Datapoint:
    """One monitored entity (state or attribute) mapped to an IOA.

    The transmitted value is ``HA value * scale + offset``. ``type_id`` is
    the name of the type without time tag, e.g. ``"M_ME_NC_1"``.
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

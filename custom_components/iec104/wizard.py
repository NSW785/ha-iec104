"""Entity wizard: automatic data point proposals and IOA allocation.

Pure logic without flow handling (docs/SETUP_UX.md, 3.2, 3.4, 3.5); the
options flow feeds it entity snapshots and shows the result.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Final

from .datapoints import Datapoint

# Options keys of the address and default settings.
CONF_START_STATUS: Final = "ioa_start_status"
CONF_START_MEASURED: Final = "ioa_start_measured"
CONF_START_COMMAND: Final = "ioa_start_command"
CONF_START_SETPOINT: Final = "ioa_start_setpoint"
CONF_MEASURED_FORMAT: Final = "measured_format"
CONF_DEFAULT_TIMESTAMP: Final = "default_timestamp"

NO_VALUE: Final = "\u2013"  # en dash for empty table cells

MEASURED_FORMATS: Final = ("M_ME_NC_1", "M_ME_NB_1", "M_ME_NA_1")
# Setpoint type that matches a measured value format (same value coding).
_SETPOINT_FOR: Final = {
    "M_ME_NA_1": "C_SE_NA_1",
    "M_ME_NB_1": "C_SE_NB_1",
    "M_ME_NC_1": "C_SE_NC_1",
}


class Category(StrEnum):
    """Address range a type belongs to."""

    STATUS = "status"
    MEASURED = "measured"
    COMMAND = "command"
    SETPOINT = "setpoint"


CATEGORY_TYPES: Final[dict[Category, tuple[str, ...]]] = {
    Category.STATUS: ("M_SP_NA_1", "M_DP_NA_1"),
    Category.MEASURED: ("M_ME_NC_1", "M_ME_NB_1", "M_ME_NA_1"),
    Category.COMMAND: ("C_SC_NA_1", "C_DC_NA_1", "C_RC_NA_1"),
    Category.SETPOINT: ("C_SE_NC_1", "C_SE_NB_1", "C_SE_NA_1"),
}


def category(type_id: str) -> Category:
    """Return the address category of a type name."""
    for cat, types in CATEGORY_TYPES.items():
        if type_id in types:
            return cat
    raise ValueError(f"unknown type {type_id}")


@dataclass(frozen=True, slots=True)
class AddressSettings:
    """Start addresses per category and defaults for new points."""

    start_status: int = 1
    start_measured: int = 10001
    start_command: int = 20001
    start_setpoint: int = 30001
    measured_format: str = "M_ME_NC_1"
    timestamp: bool = True

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> AddressSettings:
        """Read the settings from the entry options (defaults if unset)."""
        default = cls()
        return cls(
            start_status=int(options.get(CONF_START_STATUS, default.start_status)),
            start_measured=int(
                options.get(CONF_START_MEASURED, default.start_measured)
            ),
            start_command=int(options.get(CONF_START_COMMAND, default.start_command)),
            start_setpoint=int(
                options.get(CONF_START_SETPOINT, default.start_setpoint)
            ),
            measured_format=str(
                options.get(CONF_MEASURED_FORMAT, default.measured_format)
            ),
            timestamp=bool(options.get(CONF_DEFAULT_TIMESTAMP, default.timestamp)),
        )

    def start(self, cat: Category) -> int:
        """Return the start address of a category."""
        return {
            Category.STATUS: self.start_status,
            Category.MEASURED: self.start_measured,
            Category.COMMAND: self.start_command,
            Category.SETPOINT: self.start_setpoint,
        }[cat]


class IoaAllocator:
    """Hand out the next free IOA of a category's range."""

    def __init__(self, settings: AddressSettings, used: Iterable[int]) -> None:
        """Start with the addresses already in use."""
        self._settings = settings
        self._used = set(used)
        self.overflow: set[int] = set()

    def next(self, cat: Category) -> int:
        """Return and reserve the next free IOA at or after the range start.

        If the range is full up to the next higher start address, the
        address is still taken from behind it and recorded in ``overflow``.
        """
        start = self._settings.start(cat)
        limit = min(
            (
                self._settings.start(other)
                for other in Category
                if self._settings.start(other) > start
            ),
            default=None,
        )
        ioa = start
        while ioa in self._used:
            ioa += 1
        self._used.add(ioa)
        if limit is not None and ioa >= limit:
            self.overflow.add(ioa)
        return ioa


@dataclass(frozen=True, slots=True)
class EntityInfo:
    """What the wizard needs to know about one entity."""

    entity_id: str
    name: str
    state: str | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        """Return the entity's domain."""
        return self.entity_id.split(".", 1)[0]


class SkipReason(StrEnum):
    """Why an entity got no data points (translation keys)."""

    UNSUPPORTED = "unsupported"
    NOT_NUMERIC = "not_numeric"
    MAPPED = "mapped"


@dataclass(slots=True)
class Proposal:
    """Proposed data points of one entity, or why there are none."""

    entity: EntityInfo
    points: list[Datapoint] = field(default_factory=list)
    skipped: SkipReason | None = None


STATUS_DOMAINS: Final = frozenset({"binary_sensor", "device_tracker", "person"})
SWITCH_DOMAINS: Final = frozenset(
    {"switch", "light", "fan", "input_boolean", "siren", "automation"}
)
DOUBLE_DOMAINS: Final = frozenset({"cover", "valve"})
TRIGGER_DOMAINS: Final = frozenset({"button", "input_button", "scene", "script"})
NUMBER_DOMAINS: Final = frozenset({"number", "input_number"})
TEMPERATURE_DOMAINS: Final = frozenset({"climate", "water_heater"})
SUPPORTED_DOMAINS: Final = sorted(
    STATUS_DOMAINS
    | SWITCH_DOMAINS
    | DOUBLE_DOMAINS
    | TRIGGER_DOMAINS
    | NUMBER_DOMAINS
    | TEMPERATURE_DOMAINS
    | {"sensor"}
)

# Light brightness as percent: monitoring 0..255 * 100/255, setpoint in %.
_BRIGHTNESS_SCALE: Final = 100 / 255


def is_numeric(info: EntityInfo) -> bool:
    """Return True if a sensor reports numbers.

    A sensor without a usable state counts as numeric if it has a unit or a
    state class, the marks of a measurement sensor.
    """
    if info.state not in (None, "unknown", "unavailable"):
        try:
            return math.isfinite(float(info.state))
        except ValueError:
            return False
    attrs = info.attributes
    return bool(attrs.get("unit_of_measurement") or attrs.get("state_class"))


def supports_brightness(info: EntityInfo) -> bool:
    """Return True for a light with a color mode beyond on/off."""
    modes = info.attributes.get("supported_color_modes") or []
    return bool(set(modes) - {"onoff", "unknown"})


def propose(
    entities: Iterable[EntityInfo],
    settings: AddressSettings,
    existing: Iterable[Datapoint] = (),
    *,
    brightness: bool = False,
) -> tuple[list[Proposal], set[int]]:
    """Propose data points for entities; return them and overflowed IOAs.

    Entities that already have data points are skipped. Commands and
    setpoints are linked to their status point (``feedback_ioa``).
    """
    existing = list(existing)
    mapped = {dp.entity_id for dp in existing}
    alloc = IoaAllocator(settings, (dp.ioa for dp in existing))
    proposals: list[Proposal] = []
    for info in entities:
        proposal = Proposal(info)
        proposals.append(proposal)
        if info.entity_id in mapped:
            proposal.skipped = SkipReason.MAPPED
            continue
        mapped.add(info.entity_id)
        skipped = _propose_points(proposal, settings, alloc, brightness=brightness)
        if skipped is not None:
            proposal.skipped = skipped
    return proposals, alloc.overflow


def _propose_points(  # noqa: PLR0911
    proposal: Proposal,
    settings: AddressSettings,
    alloc: IoaAllocator,
    *,
    brightness: bool,
) -> SkipReason | None:
    info = proposal.entity
    domain = info.domain
    points = proposal.points
    entity_id = info.entity_id
    stamp = settings.timestamp
    measured = settings.measured_format
    setpoint = _SETPOINT_FOR[measured]

    def monitor(type_id: str, attribute: str | None = None, **kw: Any) -> Datapoint:
        dp = Datapoint(
            alloc.next(category(type_id)),
            type_id,
            entity_id,
            attribute=attribute,
            timestamp=stamp,
            **kw,
        )
        points.append(dp)
        return dp

    def command(type_id: str, feedback: Datapoint | None, **kw: Any) -> None:
        points.append(
            Datapoint(
                alloc.next(category(type_id)),
                type_id,
                entity_id,
                feedback_ioa=feedback.ioa if feedback else None,
                **kw,
            )
        )

    if domain in STATUS_DOMAINS:
        monitor("M_SP_NA_1")
        return None
    if domain in SWITCH_DOMAINS:
        status = monitor("M_SP_NA_1")
        command("C_SC_NA_1", status)
        if brightness and domain == "light" and supports_brightness(info):
            level = monitor(measured, "brightness", scale=_BRIGHTNESS_SCALE)
            command(
                setpoint,
                level,
                service="turn_on",
                value_key="brightness_pct",
            )
        return None
    if domain in DOUBLE_DOMAINS:
        command("C_DC_NA_1", monitor("M_DP_NA_1"))
        return None
    if domain in TRIGGER_DOMAINS:
        command("C_SC_NA_1", None)
        return None
    if domain == "sensor":
        if not is_numeric(info):
            return SkipReason.NOT_NUMERIC
        monitor(measured)
        return None
    if domain in NUMBER_DOMAINS:
        command(setpoint, monitor(measured))
        return None
    if domain in TEMPERATURE_DOMAINS:
        monitor(measured, "current_temperature")
        command(setpoint, monitor(measured, "temperature"))
        return None
    return SkipReason.UNSUPPORTED


def remove_points(
    points: Iterable[Datapoint],
    *,
    entities: Iterable[str] = (),
    ioas: Iterable[int] = (),
) -> list[Datapoint]:
    """Remove points by entity or IOA; drop dangling ``feedback_ioa`` links."""
    entities, ioas = set(entities), set(ioas)
    keep = [dp for dp in points if dp.entity_id not in entities and dp.ioa not in ioas]
    monitored = {dp.ioa for dp in keep if not dp.is_command}
    return [
        replace(dp, feedback_ioa=None)
        if dp.feedback_ioa is not None and dp.feedback_ioa not in monitored
        else dp
        for dp in keep
    ]


def md_escape(text: str) -> str:
    """Escape text for a cell of a markdown table."""
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def datapoint_rows(
    proposals: Iterable[Proposal],
    type_names: Mapping[str, str],
    skip_names: Mapping[str, str],
    overflow: Iterable[int] = (),
) -> list[str]:
    """Return the rows of the preview table: entity, entity ID, type, IOA.

    ``type_names`` maps lower-case type names, ``skip_names`` skip reasons
    to translated texts. IOAs outside their range are marked with ⚠️.
    """
    over = set(overflow)
    rows: list[str] = []
    for proposal in proposals:
        name = md_escape(proposal.entity.name)
        entity = f"`{proposal.entity.entity_id}`"
        if proposal.skipped is not None:
            reason = skip_names.get(proposal.skipped.value, proposal.skipped.value)
            rows.append(f"| {name} | {entity} | {NO_VALUE} | {md_escape(reason)} |")
            continue
        for index, dp in enumerate(proposal.points):
            label = type_names.get(dp.type_id.lower(), dp.type_id)
            if dp.attribute:
                label = f"{label} · {dp.attribute}"
            ioa = f"{dp.ioa} ⚠️" if dp.ioa in over else str(dp.ioa)
            first = index == 0
            rows.append(
                f"| {name if first else ''} | {entity if first else ''} "
                f"| {md_escape(label)} | {ioa} |"
            )
    return rows

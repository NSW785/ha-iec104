"""Controlled station: process image and monitoring-direction procedures.

* general (station) interrogation: C_IC_NA_1 act -> ACT_CON, data with
  COT 20, ACT_TERM
* spontaneous transmission (COT 3) with deadband for measured values
* cyclic transmission (COT 1) of measured values
* event buffer per redundancy group while no connection is active
* end of initialization (M_EI_NA_1) after the first STARTDT per connection
* clock synchronization (C_CS_NA_1) and test command (C_TS_TA_1)
* commands and setpoints (C_SC/C_DC/C_RC/C_SE, NA and TA): direct execute
  or select-before-operate, ACT_CON after the application callback returns
  (negative if it raises), ACT_TERM, return information (COT 11) on the
  linked status point

The station implements the server's handler callbacks and has no knowledge
of Home Assistant. It only needs objects that look like
:class:`StationConnection`.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from math import isfinite
from time import monotonic, time
from typing import Protocol

from . import asdu as codec
from .asdu import (
    MAX_IOA,
    Asdu,
    ClockSync,
    Command,
    DoublePoint,
    EndOfInitialization,
    FloatValue,
    InfoObject,
    Interrogation,
    MeasuredObject,
    NormalizedValue,
    ScaledValue,
    Setpoint,
    SinglePoint,
    TestCommand,
)
from .cp56 import Cp56Time
from .errors import DecodeError
from .types import (
    COI_LOCAL_POWER_ON,
    COMMAND_TIME_TAGGED,
    GLOBAL_COMMON_ADDRESS,
    GOOD,
    MEASURED_TYPES,
    QOI_STATION,
    SETPOINT_TYPES,
    TIME_TAGGED,
    Cot,
    DoublePointValue,
    Quality,
    TypeID,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_GROUP = "default"

type PointValue = bool | int | float

# Allowed causes per received control-direction type.
_ALLOWED_COTS: dict[TypeID, frozenset[int]] = {
    TypeID.C_IC_NA_1: frozenset({Cot.ACTIVATION, Cot.DEACTIVATION}),
    TypeID.C_CS_NA_1: frozenset({Cot.ACTIVATION}),
    TypeID.C_TS_TA_1: frozenset({Cot.ACTIVATION}),
}
# Received command type (NA or TA) -> type without time tag.
_COMMAND_BASE: dict[TypeID, TypeID] = {
    t: base for base, timed in COMMAND_TIME_TAGGED.items() for t in (base, timed)
}
_ALLOWED_COTS |= {
    t: frozenset({Cot.ACTIVATION, Cot.DEACTIVATION}) for t in _COMMAND_BASE
}
# Types that may be addressed to the global common address 0xFFFF.
_BROADCAST_TYPES = frozenset({TypeID.C_IC_NA_1, TypeID.C_CS_NA_1})


class StationConnection(Protocol):
    """What the station needs from a connection."""

    @property
    def group(self) -> str:
        """Return the redundancy group name."""
        ...

    @property
    def is_started(self) -> bool:
        """Return True if ASDUs can be sent."""
        ...

    def send_asdu(self, asdu: bytes) -> None:
        """Send an ASDU."""


@dataclass(frozen=True, slots=True)
class PointConfig:
    """A monitoring point.

    ``type_id`` is the type without time tag; ``timestamp`` selects the
    time-tagged variant for spontaneous transmission. Interrogation and
    cyclic responses always use the type without time tag.
    Deadbands are in transmitted units (after scaling); a change is sent if
    it reaches either configured deadband, or on any change if none is set.
    """

    ioa: int
    type_id: TypeID
    timestamp: bool = False
    deadband_abs: float = 0.0
    deadband_pct: float = 0.0
    range_min: float = 0.0
    range_max: float = 0.0
    cyclic_s: float = 0.0

    def __post_init__(self) -> None:
        """Validate the point."""
        if not 1 <= self.ioa <= MAX_IOA:
            raise ValueError(f"IOA must be 1..{MAX_IOA}, got {self.ioa}")
        if self.type_id not in TIME_TAGGED:
            raise ValueError(f"{self.type_id!r} is not a monitoring type")
        if min(self.deadband_abs, self.deadband_pct, self.cyclic_s) < 0:
            raise ValueError("deadband and cyclic interval must not be negative")
        measured = self.type_id in MEASURED_TYPES
        if not measured and (self.deadband_abs or self.deadband_pct or self.cyclic_s):
            raise ValueError("deadband and cyclic need a measured value type")
        if self.deadband_pct and self.range_max <= self.range_min:
            raise ValueError("deadband_pct needs range_max > range_min")


@dataclass(frozen=True, slots=True)
class CommandConfig:
    """A command or setpoint point; ``type_id`` is the type without time tag.

    The time-tagged variant (TA/TB/TC) is accepted as well.
    ``feedback_ioa`` names the monitoring point whose next change after the
    command is sent with COT 11 (return information, remote).
    """

    ioa: int
    type_id: TypeID
    select_before_operate: bool = False
    act_term: bool = True
    feedback_ioa: int | None = None

    def __post_init__(self) -> None:
        """Validate the point."""
        if not 1 <= self.ioa <= MAX_IOA:
            raise ValueError(f"IOA must be 1..{MAX_IOA}, got {self.ioa}")
        if self.type_id not in COMMAND_TIME_TAGGED:
            raise ValueError(f"{self.type_id!r} is not a command type")


@dataclass(frozen=True, slots=True)
class CommandRequest:
    """A command handed to the application.

    ``value``: bool for C_SC; 1 (OFF/LOWER) or 2 (ON/HIGHER) for C_DC and
    C_RC; the setpoint (int for C_SE_NB, float otherwise) for C_SE.
    """

    ioa: int
    type_id: TypeID  # as received (NA or TA)
    value: PointValue
    qualifier: int = 0
    time: Cp56Time | None = None


type OnCommand = Callable[[CommandRequest], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class StationConfig:
    """Station parameters."""

    common_address: int
    groups: tuple[str, ...] = (DEFAULT_GROUP,)
    timezone: tzinfo = UTC
    send_end_of_init: bool = True
    event_buffer_size: int = 1000
    apply_clock_offset: bool = False
    select_timeout: float = 10.0
    command_timeout: float = 30.0  # application callback; then negative ACT_CON
    return_window: float = 30.0  # how long after a command COT 11 is used
    reject_qualifier: bool = False  # reject QU/QL != 0 instead of ignoring it
    max_command_age: float = 0.0  # time-tagged commands; 0 = no check (V-3)

    def __post_init__(self) -> None:
        """Validate the parameters."""
        if not 1 <= self.common_address <= 0xFFFE:
            raise ValueError(f"common address must be 1..65534: {self.common_address}")
        if self.event_buffer_size < 1:
            raise ValueError("event_buffer_size must be at least 1")


@dataclass(slots=True)
class StationStatistics:
    """Counters for diagnostics."""

    interrogations: int = 0
    events_sent: int = 0
    buffer_overflows: int = 0
    asdus_rejected: int = 0
    commands: int = 0
    commands_failed: int = 0
    clock_deviation: float | None = None  # seconds, SCADA time - station time
    last_error: str | None = None  # most recent failed command
    last_error_time: float | None = None  # time.time()


@dataclass(slots=True)
class _Point:
    config: PointConfig
    value: PointValue
    quality: Quality
    time: datetime
    sent: PointValue | None = None  # last transmitted value (deadband reference)


@dataclass(slots=True)
class _Cyclic:
    interval: float
    ioas: list[int]
    due: float = 0.0


@dataclass(slots=True)
class _Selection:
    conn: StationConnection
    value: float
    deadline: float


@dataclass(slots=True)
class _Return:
    executing: bool = True
    changed: bool = False
    deadline: float = 0.0


@dataclass(slots=True)
class _Runtime:
    active: dict[str, StationConnection] = field(default_factory=dict)
    buffers: dict[str, deque[bytes]] = field(default_factory=dict)
    initialized: weakref.WeakSet[StationConnection] = field(
        default_factory=weakref.WeakSet
    )
    clock_offset: timedelta = timedelta(0)
    timer: asyncio.TimerHandle | None = None
    selections: dict[int, _Selection] = field(default_factory=dict)
    busy: set[int] = field(default_factory=set)
    returns: dict[int, _Return] = field(default_factory=dict)
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


def _coerce(type_id: TypeID, value: PointValue) -> PointValue:
    if type_id is TypeID.M_SP_NA_1:
        return bool(value)
    if type_id is TypeID.M_DP_NA_1:
        return DoublePointValue(int(value))
    if type_id is TypeID.M_ME_NB_1:
        return round(value)
    return float(value)


class ControlledStation:
    """Process image and monitoring procedures of one common address."""

    def __init__(
        self,
        config: StationConfig,
        points: Iterable[PointConfig],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        commands: Iterable[CommandConfig] = (),
        on_command: OnCommand | None = None,
        monotonic_clock: Callable[[], float] = monotonic,
    ) -> None:
        """Create the station; every point starts invalid (IV) with value 0.

        Raises:
            ValueError: on duplicate IOAs or an unknown ``feedback_ioa``.

        """
        self.config = config
        self.statistics = StationStatistics()
        self._clock = clock
        self._monotonic = monotonic_clock
        self._on_command = on_command
        self._points: dict[int, _Point] = {}
        self._commands: dict[int, CommandConfig] = {}
        self._cyclic: list[_Cyclic] = []
        self._rt = _Runtime(buffers={g: deque() for g in config.groups})
        self._install(*self._build(points, commands))

    # ----------------------------------------------------------- public API

    def set_points(
        self,
        points: Iterable[PointConfig],
        commands: Iterable[CommandConfig] = (),
    ) -> None:
        """Replace the point list at runtime, keeping connections open.

        Points whose IOA and type stay the same keep their value, quality
        and deadband reference; new points start invalid (IV). Pending
        selections and return information of removed or changed command
        points are discarded. Cyclic transmission restarts if it was
        running.

        Raises:
            ValueError: on duplicate IOAs or an unknown ``feedback_ioa``;
                nothing is changed then.

        """
        new_points, new_commands = self._build(points, commands)
        rt = self._rt
        for ioa, cc in list(self._commands.items()):
            if new_commands.get(ioa) != cc:
                rt.selections.pop(ioa, None)
        for ioa in list(rt.returns):
            if ioa not in new_points:
                del rt.returns[ioa]
        running = rt.timer is not None
        if running:
            assert rt.timer is not None
            rt.timer.cancel()
            rt.timer = None
        self._install(new_points, new_commands)
        if running:
            self.start()

    def _build(
        self, points: Iterable[PointConfig], commands: Iterable[CommandConfig]
    ) -> tuple[dict[int, _Point], dict[int, CommandConfig]]:
        """Validate a point list and create its runtime state."""
        built: dict[int, _Point] = {}
        now = self._clock()
        for pc in points:
            if pc.ioa in built:
                raise ValueError(f"duplicate IOA {pc.ioa}")
            old = self._points.get(pc.ioa)
            if old is not None and old.config.type_id is pc.type_id:
                built[pc.ioa] = _Point(pc, old.value, old.quality, old.time, old.sent)
            else:
                built[pc.ioa] = _Point(pc, _coerce(pc.type_id, 0), Quality.IV, now)
        cmds: dict[int, CommandConfig] = {}
        for cc in commands:
            if cc.ioa in built or cc.ioa in cmds:
                raise ValueError(f"duplicate IOA {cc.ioa}")
            if cc.feedback_ioa is not None and cc.feedback_ioa not in built:
                raise ValueError(f"feedback IOA {cc.feedback_ioa} is no status point")
            cmds[cc.ioa] = cc
        return built, cmds

    def _install(
        self, points: dict[int, _Point], commands: dict[int, CommandConfig]
    ) -> None:
        self._points, self._commands = points, commands
        cyclic: dict[float, list[int]] = defaultdict(list)
        for p in points.values():
            if p.config.cyclic_s:
                cyclic[p.config.cyclic_s].append(p.config.ioa)
        self._cyclic = [_Cyclic(i, sorted(ioas)) for i, ioas in sorted(cyclic.items())]

    @property
    def events_buffered(self) -> int:
        """Return the number of events waiting for a connection."""
        return sum(len(b) for b in self._rt.buffers.values())

    def __contains__(self, ioa: int) -> bool:
        """Return True if a point with this IOA exists."""
        return ioa in self._points

    def update(
        self,
        ioa: int,
        value: PointValue | None,
        quality: Quality = GOOD,
        time: datetime | None = None,
        *,
        spontaneous: bool = True,
    ) -> bool:
        """Update a point; return True if a spontaneous event was produced.

        ``value`` None keeps the previous value (quality-only update).
        ``spontaneous`` False only updates the image (initial load).

        Raises:
            KeyError: if the IOA is unknown.

        """
        p = self._points[ioa]
        cfg = p.config
        new = p.value if value is None else _coerce(cfg.type_id, value)
        changed = quality != p.quality or self._significant(p, new)
        p.value, p.quality = new, quality
        p.time = time or self._clock()
        if not spontaneous:
            p.sent = new
            return False
        if not changed:
            return False
        p.sent = new
        cot = Cot.SPONTANEOUS
        ret = self._rt.returns.get(ioa)
        if ret is not None:
            if ret.executing:  # sent after ACT_CON, see _finish_return
                ret.changed = True
                return True
            del self._rt.returns[ioa]
            if self._monotonic() <= ret.deadline:
                cot = Cot.RETURN_REMOTE
        self._emit(p, cot)
        return True

    def start(self) -> None:
        """Start cyclic transmission (needs a running event loop)."""
        if not self._cyclic or self._rt.timer is not None:
            return
        loop = asyncio.get_running_loop()
        now = loop.time()
        for c in self._cyclic:
            c.due = now + c.interval
        self._schedule(loop, self.poll_cyclic(now))

    def stop(self) -> None:
        """Stop cyclic transmission and cancel running commands."""
        if self._rt.timer is not None:
            self._rt.timer.cancel()
            self._rt.timer = None
        for task in self._rt.tasks:
            task.cancel()

    def poll_cyclic(self, now: float) -> float | None:
        """Send due cyclic data; return the next due time (monotonic)."""
        for c in self._cyclic:
            if now < c.due:
                continue
            c.due += c.interval
            if c.due <= now:  # fell behind: skip missed cycles, no burst
                c.due = now + c.interval
            by_type: dict[TypeID, list[InfoObject]] = defaultdict(list)
            for ioa in c.ioas:
                p = self._points[ioa]
                by_type[p.config.type_id].append(self._object(p, with_time=False))
            for type_id, objects in by_type.items():
                for raw in codec.encode_many(type_id, Cot.PERIODIC, self._ca, objects):
                    for conn in self._rt.active.values():
                        self._send(conn, raw)
        return min((c.due for c in self._cyclic), default=None)

    # ------------------------------------------------- server handler API

    def data_transfer_started(self, conn: StationConnection) -> None:
        """Send end of initialization once per connection, then buffered events."""
        rt = self._rt
        rt.active[conn.group] = conn
        if self.config.send_end_of_init and conn not in rt.initialized:
            obj = EndOfInitialization(0, COI_LOCAL_POWER_ON)
            asdu = Asdu(TypeID.M_EI_NA_1, Cot.INITIALIZED, self._ca, (obj,))
            self._send(conn, asdu.encode())
        rt.initialized.add(conn)
        buffer = rt.buffers.setdefault(conn.group, deque())
        while buffer and conn.is_started:
            self._send(conn, buffer.popleft())

    def data_transfer_stopped(
        self, conn: StationConnection, unsent: list[bytes]
    ) -> None:
        """Forget the active connection; keep its never-sent events."""
        if self._rt.active.get(conn.group) is conn:
            del self._rt.active[conn.group]
        self._requeue(conn.group, unsent)

    def connection_closed(self, conn: StationConnection, pending: list[bytes]) -> None:
        """Forget the connection; keep its unacknowledged events (V-2)."""
        self.data_transfer_stopped(conn, pending)

    def asdu_received(self, conn: StationConnection, raw: bytes) -> None:
        """Validate and handle a control-direction ASDU."""
        if (reply := self._handle(conn, raw)) is None:
            return
        for asdu in reply:
            self._send(conn, asdu)

    # ------------------------------------------------------------ internals

    @property
    def _ca(self) -> int:
        return self.config.common_address

    def _significant(self, p: _Point, new: PointValue) -> bool:
        cfg = p.config
        if p.sent is None or cfg.type_id not in MEASURED_TYPES:
            return new != p.sent
        delta = abs(float(new) - float(p.sent))
        limits = [cfg.deadband_abs] if cfg.deadband_abs else []
        if cfg.deadband_pct:
            limits.append(cfg.deadband_pct / 100 * (cfg.range_max - cfg.range_min))
        return delta >= min(limits) if limits else delta != 0

    def _object(self, p: _Point, *, with_time: bool) -> MeasuredObject:
        time = None
        if with_time:
            moment = p.time
            if self.config.apply_clock_offset:
                moment += self._rt.clock_offset
            time = Cp56Time.from_datetime(moment, self.config.timezone)
        v, q, ioa = p.value, p.quality, p.config.ioa
        match p.config.type_id:
            case TypeID.M_SP_NA_1:
                return SinglePoint(ioa, bool(v), q, time)
            case TypeID.M_DP_NA_1:
                return DoublePoint(ioa, DoublePointValue(int(v)), q, time)
            case TypeID.M_ME_NA_1:
                return NormalizedValue(ioa, float(v), q, time)
            case TypeID.M_ME_NB_1:
                return ScaledValue(ioa, int(v), q, time)
            case _:
                return FloatValue(ioa, float(v), q, time)

    def _emit(self, p: _Point, cot: Cot) -> None:
        cfg = p.config
        type_id = TIME_TAGGED[cfg.type_id] if cfg.timestamp else cfg.type_id
        obj = self._object(p, with_time=cfg.timestamp)
        self._distribute(Asdu(type_id, cot, self._ca, (obj,)).encode())

    def _distribute(self, raw: bytes) -> None:
        rt = self._rt
        self.statistics.events_sent += 1
        for group, buffer in rt.buffers.items():
            conn = rt.active.get(group)
            if conn is not None and conn.is_started:
                self._send(conn, raw)
                continue
            if len(buffer) >= self.config.event_buffer_size:
                buffer.popleft()
                self.statistics.buffer_overflows += 1
            buffer.append(raw)

    def _requeue(self, group: str, asdus: list[bytes]) -> None:
        """Resend events (COT 3/11) that the peer has not acknowledged.

        VERIFY: unacknowledged events go back into the group's buffer with
        their original time tag; other ASDUs (GI data, confirmations) are
        dropped (DECISIONS.md V-2). Events may be delivered twice.
        """
        events = [
            raw
            for raw in asdus
            if len(raw) > 2 and raw[2] & 0x3F in (Cot.SPONTANEOUS, Cot.RETURN_REMOTE)
        ]
        if not events:
            return
        conn = self._rt.active.get(group)
        if conn is not None and conn.is_started:
            for raw in events:
                self._send(conn, raw)
            return
        buffer = self._rt.buffers.setdefault(group, deque())
        buffer.extendleft(reversed(events))
        while len(buffer) > self.config.event_buffer_size:
            buffer.popleft()  # the oldest events go first
            self.statistics.buffer_overflows += 1

    def _send(self, conn: StationConnection, raw: bytes) -> None:
        if conn.is_started:
            conn.send_asdu(raw)
        else:
            _LOGGER.debug("Dropping ASDU, data transfer not started: %s", raw.hex())

    def _reject(self, raw: bytes, cot: Cot, why: str) -> list[bytes]:
        self.statistics.asdus_rejected += 1
        _LOGGER.info("Rejecting ASDU (%s, COT %d): %s", why, cot, raw.hex(" "))
        return [codec.mirror(raw, cot, negative=True)]

    def _handle(  # noqa: PLR0911
        self, conn: StationConnection, raw: bytes
    ) -> list[bytes] | None:
        try:
            header = codec.decode_header(raw)
        except DecodeError as err:
            # VERIFY: malformed ASDUs are dropped (logged), not answered.
            self.statistics.asdus_rejected += 1
            _LOGGER.warning("Dropping malformed ASDU %s: %s", raw.hex(" "), err)
            return None
        if header.type_id not in _ALLOWED_COTS:
            return self._reject(raw, Cot.UNKNOWN_TYPE, "unsupported type")
        type_id = TypeID(header.type_id)
        ca = header.common_address
        if ca != self._ca and not (
            ca == GLOBAL_COMMON_ADDRESS and type_id in _BROADCAST_TYPES
        ):
            return self._reject(raw, Cot.UNKNOWN_COMMON_ADDRESS, "unknown CA")
        if header.cot not in _ALLOWED_COTS[type_id]:
            # VERIFY: invalid COT for a known type -> COT 45 (DECISIONS.md V-6).
            return self._reject(raw, Cot.UNKNOWN_CAUSE, "invalid cause")
        try:
            request = codec.decode(raw)
        except DecodeError as err:
            self.statistics.asdus_rejected += 1
            _LOGGER.warning("Dropping malformed %s: %s", type_id.name, err)
            return None
        if type_id in _COMMAND_BASE:
            return self._command(conn, raw, request)
        obj = request.objects[0]
        if len(request.objects) != 1 or obj.ioa != 0:
            return self._reject(raw, Cot.UNKNOWN_IOA, "IOA must be 0")
        match obj:
            case Interrogation():
                return self._interrogation(request, obj)
            case ClockSync():
                return [self._confirm(request, obj, self._clock_sync(obj))]
            case TestCommand():
                return [self._confirm(request, obj)]
        return None  # pragma: no cover - _ALLOWED_COTS limits the types

    def _command(
        self, conn: StationConnection, raw: bytes, request: Asdu
    ) -> list[bytes] | None:
        obj = request.objects[0]
        assert isinstance(obj, Command | Setpoint)
        cfg = self._commands.get(obj.ioa)
        if (
            len(request.objects) != 1
            or cfg is None
            or _COMMAND_BASE[request.type_id] is not cfg.type_id
        ):
            # VERIFY: a known IOA addressed with another command type is
            # answered like an unknown IOA (COT 47).
            return self._reject(raw, Cot.UNKNOWN_IOA, "no such command point")
        rt = self._rt
        if request.cot == Cot.DEACTIVATION:
            selection = rt.selections.get(obj.ioa)
            ok = selection is not None and selection.conn is conn
            if ok:
                del rt.selections[obj.ioa]
            return [codec.mirror(raw, Cot.DEACTIVATION_CON, negative=not ok)]
        if obj.time is not None and self._too_old(obj.time):
            # VERIFY: too old time-tagged commands get no response (V-3).
            _LOGGER.warning("Ignoring outdated command %s", raw.hex(" "))
            return None
        error = self._command_error(conn, cfg, obj)
        if request.test:
            # VERIFY: test ASDUs (T=1) never actuate; negative ACT_CON (V-16).
            error = "test bit set, not executed"
        if error is None and obj.select:
            deadline = self._monotonic() + self.config.select_timeout
            rt.selections[obj.ioa] = _Selection(conn, obj.value, deadline)
            return [codec.mirror(raw, Cot.ACTIVATION_CON, negative=False)]
        if error is not None:
            self.statistics.commands_failed += 1
            _LOGGER.info("Negative ACT_CON (%s): %s", error, raw.hex(" "))
            return [codec.mirror(raw, Cot.ACTIVATION_CON, negative=True)]
        rt.busy.add(obj.ioa)
        task = asyncio.get_running_loop().create_task(
            self._execute(conn, raw, cfg, self._request(request.type_id, obj))
        )
        rt.tasks.add(task)
        task.add_done_callback(rt.tasks.discard)
        return None

    def _command_error(  # noqa: PLR0911
        self, conn: StationConnection, cfg: CommandConfig, obj: Command | Setpoint
    ) -> str | None:
        rt = self._rt
        if self._on_command is None:
            return "commands are not handled"
        if obj.ioa in rt.busy:
            return "previous command still running"
        if self.config.reject_qualifier and obj.qualifier:
            return "qualifier not supported"
        if isinstance(obj, Command):
            if cfg.type_id is not TypeID.C_SC_NA_1 and obj.value not in (1, 2):
                return f"value {obj.value} not permitted"
        elif not isfinite(obj.value):
            return "setpoint not finite"
        if obj.select:
            return None if cfg.select_before_operate else "select on direct point"
        if not cfg.select_before_operate:
            return None
        selection = rt.selections.pop(obj.ioa, None)
        if selection is None or selection.conn is not conn:
            return "execute without select"
        if selection.value != obj.value:
            return "execute differs from select"
        if self._monotonic() > selection.deadline:
            return "select timed out"
        return None

    def _too_old(self, time: Cp56Time) -> bool:
        if not self.config.max_command_age:
            return False
        age = self._clock() - time.to_datetime(self.config.timezone)
        return abs(age.total_seconds()) > self.config.max_command_age

    @staticmethod
    def _request(type_id: TypeID, obj: Command | Setpoint) -> CommandRequest:
        base = _COMMAND_BASE[type_id]
        value: PointValue = obj.value
        if base is TypeID.C_SC_NA_1:
            value = bool(obj.value)
        elif base is TypeID.C_SE_NB_1:
            value = int(obj.value)
        elif base in SETPOINT_TYPES:
            value = float(obj.value)
        return CommandRequest(obj.ioa, type_id, value, obj.qualifier, obj.time)

    async def _execute(
        self,
        conn: StationConnection,
        raw: bytes,
        cfg: CommandConfig,
        request: CommandRequest,
    ) -> None:
        assert self._on_command is not None
        rt = self._rt
        if cfg.feedback_ioa is not None:
            rt.returns[cfg.feedback_ioa] = _Return()
        ok = False
        try:
            async with asyncio.timeout(self.config.command_timeout):
                await self._on_command(request)
            ok = True
        except Exception as err:
            _LOGGER.warning("Command %s failed: %r", request, err)
            self.statistics.last_error = (
                f"command {request.ioa} failed: {str(err) or type(err).__name__}"
            )
            self.statistics.last_error_time = time()
        finally:
            rt.busy.discard(cfg.ioa)
        self.statistics.commands += 1
        self.statistics.commands_failed += not ok
        self._send(conn, codec.mirror(raw, Cot.ACTIVATION_CON, negative=not ok))
        if cfg.feedback_ioa is not None:
            self._finish_return(cfg.feedback_ioa, ok)
        if ok and cfg.act_term:
            self._send(
                conn, codec.mirror(raw, Cot.ACTIVATION_TERMINATION, negative=False)
            )

    def _finish_return(self, ioa: int, ok: bool) -> None:
        ret = self._rt.returns.get(ioa)
        if ret is None or not ret.executing:
            return  # also when the point list changed while executing
        if ok and not ret.changed:
            ret.executing = False
            ret.deadline = self._monotonic() + self.config.return_window
            return
        del self._rt.returns[ioa]
        if ret.changed and ioa in self._points:
            self._emit(self._points[ioa], Cot.RETURN_REMOTE if ok else Cot.SPONTANEOUS)

    def _confirm(
        self, request: Asdu, obj: InfoObject, positive: bool = True, cot: int = 0
    ) -> bytes:
        return Asdu(
            request.type_id,
            cot or Cot.ACTIVATION_CON,
            self._ca,
            (obj,),
            request.originator,
            negative=not positive,
            test=request.test,
        ).encode()

    def _clock_sync(self, obj: ClockSync) -> bool:
        if obj.time.invalid:
            return False
        received = obj.time.to_datetime(self.config.timezone)
        deviation = received - self._clock()
        self.statistics.clock_deviation = deviation.total_seconds()
        if self.config.apply_clock_offset:
            self._rt.clock_offset = deviation
        # VERIFY: ACT_CON echoes the received time (DECISIONS.md V-5).
        return True

    def _interrogation(self, request: Asdu, obj: Interrogation) -> list[bytes]:
        if request.cot == Cot.DEACTIVATION:
            # VERIFY: the whole GI is queued at once, so none is ever running
            # when DEACT arrives; answered with negative DEACT_CON.
            return [self._confirm(request, obj, False, Cot.DEACTIVATION_CON)]
        if obj.qoi != QOI_STATION:
            # VERIFY: group interrogation is not supported (DECISIONS.md V-4).
            return [self._confirm(request, obj, positive=False)]
        self.statistics.interrogations += 1
        out = [self._confirm(request, obj)]
        by_type: dict[TypeID, list[InfoObject]] = defaultdict(list)
        for ioa in sorted(self._points):
            p = self._points[ioa]
            by_type[p.config.type_id].append(self._object(p, with_time=False))
        for type_id in sorted(by_type):
            out += codec.encode_many(
                type_id,
                Cot.INTERROGATED_STATION,
                self._ca,
                by_type[type_id],
                request.originator,
            )
        out.append(self._confirm(request, obj, cot=Cot.ACTIVATION_TERMINATION))
        return out

    def _schedule(self, loop: asyncio.AbstractEventLoop, due: float | None) -> None:
        if due is None:
            return

        def fire() -> None:
            self._schedule(loop, self.poll_cyclic(loop.time()))

        self._rt.timer = loop.call_at(due, fire)

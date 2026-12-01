"""Sans-I/O APCI session for the controlled station (IEC 60870-5-104, clause 5).

:class:`ApciSession` implements sequence numbering, the k/w flow control
window, the timers t1, t2 and t3 and the STARTDT/STOPDT/TESTFR procedures.
It performs no I/O and never reads a clock: callers pass the current
monotonic time ``now`` (seconds) into every method, which makes timer
behaviour fully deterministic in tests.

The caller

* feeds received bytes with :meth:`ApciSession.receive`,
* queues ASDUs with :meth:`ApciSession.send_asdu`,
* calls :meth:`ApciSession.tick` at :meth:`ApciSession.next_deadline`,
* writes :meth:`ApciSession.data_to_send` to the socket,
* handles :meth:`ApciSession.pop_events`, and
* closes the socket once :attr:`ApciSession.closed` is true.
"""

from __future__ import annotations

import enum
import logging
from collections import deque
from dataclasses import dataclass, field

from .apci import (
    MAX_ASDU_LENGTH,
    SEQ_MODULO,
    Frame,
    FrameParser,
    IFrame,
    SFrame,
    UFrame,
    UFunction,
    encode,
)
from .errors import ConnectionClosedError, DecodeError, NotStartedError

_LOGGER = logging.getLogger(__name__)


# Parameter ranges. VERIFY: taken from the parameter table of
# IEC 60870-5-104 clause 9.6 as remembered (t0-t2: 1-255 s, t3: 1 s - 48 h,
# k/w: 1-32767); check against the standard text.
MAX_K_W = SEQ_MODULO - 1
MAX_T0_T2 = 255.0
MAX_T3 = 48 * 3600.0


@dataclass(frozen=True, slots=True)
class ApciParameters:
    """Protocol parameters. Defaults follow IEC 60870-5-104 clause 9.6."""

    k: int = 12
    w: int = 8
    t0: float = 30.0
    t1: float = 15.0
    t2: float = 10.0
    t3: float = 20.0

    def __post_init__(self) -> None:
        """Validate ranges and the rule t2 < t1."""
        for name in ("k", "w"):
            value = getattr(self, name)
            if not 1 <= value <= MAX_K_W:
                raise ValueError(f"{name} must be in 1..{MAX_K_W}, got {value}")
        for name in ("t0", "t1", "t2"):
            value = getattr(self, name)
            if not 1 <= value <= MAX_T0_T2:
                raise ValueError(f"{name} must be in 1..{MAX_T0_T2:g} s, got {value}")
        if not 1 <= self.t3 <= MAX_T3:
            raise ValueError(f"t3 must be in 1..{MAX_T3:g} s, got {self.t3}")
        if self.t2 >= self.t1:
            raise ValueError(f"t2 ({self.t2}) must be less than t1 ({self.t1})")

    @property
    def w_exceeds_recommendation(self) -> bool:
        """Return True if w is above the recommended maximum of 2/3 k."""
        return self.w * 3 > self.k * 2


class DataTransferState(enum.Enum):
    """Data transfer state of the controlled station."""

    STOPPED = "stopped"
    STARTED = "started"
    # STOPDT act received; waiting until all sent I-frames are acknowledged
    # before STOPDT con is sent ("pending unconfirmed stopped", 104 Ed.2).
    PENDING_STOP = "pending_stop"


@dataclass(frozen=True, slots=True)
class AsduReceived:
    """An I-frame with this ASDU was received in sequence."""

    asdu: bytes


@dataclass(frozen=True, slots=True)
class DataTransferStarted:
    """STARTDT act was received and confirmed."""


@dataclass(frozen=True, slots=True)
class DataTransferStopped:
    """Data transfer stopped (STOPDT completed or forced).

    ``unsent`` holds ASDUs that were queued but never sent, in order.
    """

    unsent: tuple[bytes, ...] = ()


type SessionEvent = AsduReceived | DataTransferStarted | DataTransferStopped


@dataclass(slots=True)
class SessionCounters:
    """Frame counters for diagnostics."""

    rx_i: int = 0
    tx_i: int = 0
    rx_s: int = 0
    tx_s: int = 0
    rx_u: int = 0
    tx_u: int = 0


@dataclass(slots=True)
class _Sent:
    seq: int
    asdu: bytes
    sent_at: float


@dataclass(slots=True)
class _Timers:
    t1_test: float | None = None  # t1 for an outstanding TESTFR act
    t2: float | None = None
    t3: float | None = None


@dataclass(slots=True)
class _Seq:
    vs: int = 0  # V(S): sequence number of the next I-frame to send
    vr: int = 0  # V(R): sequence number of the next expected I-frame
    ack: int = 0  # oldest sent, unacknowledged sequence number
    recv_unacked: int = 0  # received I-frames we have not acknowledged yet


@dataclass(slots=True)
class _Buffers:
    sent: deque[_Sent] = field(default_factory=deque)
    queue: deque[bytes] = field(default_factory=deque)
    out: bytearray = field(default_factory=bytearray)
    events: list[SessionEvent] = field(default_factory=list)


class ApciSession:
    """APCI state machine of one connection, controlled-station role."""

    def __init__(self, params: ApciParameters, now: float) -> None:
        """Create a session for a freshly accepted connection."""
        self.params = params
        self.state = DataTransferState.STOPPED
        self.counters = SessionCounters()
        self.closed = False
        self.close_reason: str | None = None
        self._parser = FrameParser()
        self._seq = _Seq()
        self._buf = _Buffers()
        self._timers = _Timers(t3=now + params.t3)

    # ------------------------------------------------------------------ API

    @property
    def is_started(self) -> bool:
        """Return True if new ASDUs may be sent."""
        return self.state is DataTransferState.STARTED and not self.closed

    @property
    def unacknowledged(self) -> int:
        """Return the number of sent but unacknowledged I-frames."""
        return len(self._buf.sent)

    @property
    def queued(self) -> int:
        """Return the number of ASDUs waiting for the k window."""
        return len(self._buf.queue)

    def receive(self, data: bytes, now: float) -> None:
        """Process bytes received from the peer."""
        if self.closed or not data:
            return
        self._timers.t3 = now + self.params.t3
        self._parser.feed(data)
        try:
            while not self.closed:
                frame = self._parser.next_frame()
                if frame is None:
                    break
                self._handle_frame(frame, now)
        except DecodeError as err:
            self.close(f"invalid frame: {err}")

    def send_asdu(self, asdu: bytes, now: float) -> None:
        """Queue an ASDU; it is sent as soon as the k window allows.

        Raises:
            ConnectionClosedError: if the session is closed.
            NotStartedError: if data transfer is not started.
            ValueError: if the ASDU length is invalid.

        """
        if self.closed:
            raise ConnectionClosedError(self.close_reason or "closed")
        if self.state is not DataTransferState.STARTED:
            raise NotStartedError(f"data transfer is {self.state.value}")
        if not 1 <= len(asdu) <= MAX_ASDU_LENGTH:
            raise ValueError(f"ASDU length must be 1..{MAX_ASDU_LENGTH}")
        self._buf.queue.append(bytes(asdu))
        self._flush_queue(now)

    def tick(self, now: float) -> None:
        """Handle expired timers."""
        if self.closed:
            return
        timers = self._timers
        sent = self._buf.sent
        if sent and now >= sent[0].sent_at + self.params.t1:
            self.close(f"t1 expired: I-frame N(S)={sent[0].seq} not acknowledged")
            return
        if timers.t1_test is not None and now >= timers.t1_test:
            self.close("t1 expired: TESTFR act not confirmed")
            return
        if timers.t2 is not None and now >= timers.t2:
            self._send_ack()
        if timers.t3 is not None and now >= timers.t3:
            timers.t3 = now + self.params.t3
            if timers.t1_test is None:
                self._send(UFrame(UFunction.TESTFR_ACT))
                timers.t1_test = now + self.params.t1

    def next_deadline(self) -> float | None:
        """Return the earliest time at which :meth:`tick` must be called."""
        if self.closed:
            return None
        timers = self._timers
        candidates = [
            t for t in (timers.t1_test, timers.t2, timers.t3) if t is not None
        ]
        if self._buf.sent:
            candidates.append(self._buf.sent[0].sent_at + self.params.t1)
        return min(candidates) if candidates else None

    def data_to_send(self) -> bytes:
        """Return and clear the bytes that must be written to the socket."""
        data = bytes(self._buf.out)
        self._buf.out.clear()
        return data

    def pop_events(self) -> list[SessionEvent]:
        """Return and clear pending events."""
        events = self._buf.events
        self._buf.events = []
        return events

    def pending_asdus(self) -> list[bytes]:
        """Return sent-but-unacknowledged and queued ASDUs, oldest first."""
        return [s.asdu for s in self._buf.sent] + list(self._buf.queue)

    def force_stop(self) -> None:
        """Stop data transfer without a STOPDT exchange.

        Used when another connection of the same redundancy group starts
        data transfer. Unacknowledged I-frames stay tracked so late
        acknowledgements remain valid. VERIFY: behaviour per 104 Ed.2
        redundancy (DECISIONS.md, V-1).
        """
        if self.closed or self.state is DataTransferState.STOPPED:
            return
        self.state = DataTransferState.STOPPED
        self._stopped()

    def close(self, reason: str) -> None:
        """Mark the session as closed; the caller closes the socket."""
        if self.closed:
            return
        self.closed = True
        self.close_reason = reason
        self._timers = _Timers()
        _LOGGER.debug("Session closed: %s", reason)

    # ------------------------------------------------------------ internals

    def _handle_frame(self, frame: Frame, now: float) -> None:
        match frame:
            case IFrame():
                self.counters.rx_i += 1
                self._handle_i(frame, now)
            case SFrame():
                self.counters.rx_s += 1
                self._handle_ack(frame.recv_seq, now)
            case UFrame():
                self.counters.rx_u += 1
                self._handle_u(frame.function, now)

    def _handle_i(self, frame: IFrame, now: float) -> None:
        if self.state is DataTransferState.STOPPED:
            # VERIFY: 104 Ed.2 state diagram - I-frames in state STOPPED are
            # treated as a protocol violation and the connection is closed.
            self.close("I-frame received while data transfer is stopped")
            return
        seq = self._seq
        if frame.send_seq != seq.vr:
            self.close(f"sequence error: expected N(S)={seq.vr}, got {frame.send_seq}")
            return
        if not self._handle_ack(frame.recv_seq, now):
            return
        seq.vr = (seq.vr + 1) % SEQ_MODULO
        seq.recv_unacked += 1
        self._buf.events.append(AsduReceived(frame.asdu))
        if seq.recv_unacked >= self.params.w:
            self._send_ack()
        elif self._timers.t2 is None:
            self._timers.t2 = now + self.params.t2

    def _handle_ack(self, recv_seq: int, now: float) -> bool:
        """Apply a received N(R). Return False if it was invalid."""
        seq = self._seq
        acked = (recv_seq - seq.ack) % SEQ_MODULO
        outstanding = (seq.vs - seq.ack) % SEQ_MODULO
        if acked > outstanding:
            self.close(f"invalid N(R)={recv_seq}: outside window {seq.ack}..{seq.vs}")
            return False
        for _ in range(min(acked, len(self._buf.sent))):
            self._buf.sent.popleft()
        seq.ack = recv_seq
        if self.state is DataTransferState.STARTED:
            self._flush_queue(now)
        elif self.state is DataTransferState.PENDING_STOP:
            self._try_complete_stop()
        return True

    def _handle_u(self, function: UFunction, now: float) -> None:
        match function:
            case UFunction.STARTDT_ACT:
                self._send(UFrame(UFunction.STARTDT_CON))
                if self.state is not DataTransferState.STARTED:
                    self.state = DataTransferState.STARTED
                    self._buf.events.append(DataTransferStarted())
                    self._flush_queue(now)
            case UFunction.STOPDT_ACT:
                if self.state is DataTransferState.STARTED:
                    self.state = DataTransferState.PENDING_STOP
                    self._try_complete_stop()
                elif self.state is DataTransferState.STOPPED:
                    self._send(UFrame(UFunction.STOPDT_CON))
                # PENDING_STOP: repeated STOPDT act, confirmation follows.
            case UFunction.TESTFR_ACT:
                self._send(UFrame(UFunction.TESTFR_CON))
            case UFunction.TESTFR_CON:
                self._timers.t1_test = None
            case UFunction.STARTDT_CON | UFunction.STOPDT_CON:
                # VERIFY: a controlled station never sends STARTDT/STOPDT act,
                # so a confirmation is unexpected; treated as protocol error.
                self.close(f"unexpected {function.name} in controlled station")

    def _try_complete_stop(self) -> None:
        if self._buf.sent:
            return
        if self._seq.recv_unacked:
            self._send_ack()
        self._send(UFrame(UFunction.STOPDT_CON))
        self.state = DataTransferState.STOPPED
        self._stopped()

    def _stopped(self) -> None:
        unsent = tuple(self._buf.queue)
        self._buf.queue.clear()
        self._buf.events.append(DataTransferStopped(unsent))

    def _flush_queue(self, now: float) -> None:
        buf = self._buf
        seq = self._seq
        while buf.queue and len(buf.sent) < self.params.k:
            asdu = buf.queue.popleft()
            self._send(IFrame(seq.vs, seq.vr, asdu))
            buf.sent.append(_Sent(seq.vs, asdu, now))
            seq.vs = (seq.vs + 1) % SEQ_MODULO
            # The I-frame acknowledges everything received so far.
            seq.recv_unacked = 0
            self._timers.t2 = None

    def _send_ack(self) -> None:
        self._send(SFrame(self._seq.vr))
        self._seq.recv_unacked = 0
        self._timers.t2 = None

    def _send(self, frame: Frame) -> None:
        match frame:
            case IFrame():
                self.counters.tx_i += 1
            case SFrame():
                self.counters.tx_s += 1
            case UFrame():
                self.counters.tx_u += 1
        self._buf.out += encode(frame)

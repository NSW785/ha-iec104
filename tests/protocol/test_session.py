"""Tests for the sans-I/O APCI session: sequence numbers, k/w, timers."""

from __future__ import annotations

import pytest

from iec104proto.apci import (
    SEQ_MODULO,
    FrameParser,
    IFrame,
    SFrame,
    UFrame,
    UFunction,
    encode,
)
from iec104proto.errors import ConnectionClosedError, NotStartedError
from iec104proto.session import (
    ApciParameters,
    ApciSession,
    AsduReceived,
    DataTransferStarted,
    DataTransferState,
    DataTransferStopped,
)

ASDU = b"\x01\x01\x03\x00\x01\x00\x01\x00\x00\x01"  # M_SP_NA_1 spont, any payload

STARTDT_ACT = encode(UFrame(UFunction.STARTDT_ACT))
STOPDT_ACT = encode(UFrame(UFunction.STOPDT_ACT))
TESTFR_ACT = encode(UFrame(UFunction.TESTFR_ACT))
TESTFR_CON = encode(UFrame(UFunction.TESTFR_CON))


def sent_frames(session: ApciSession) -> list[IFrame | SFrame | UFrame]:
    parser = FrameParser()
    parser.feed(session.data_to_send())
    frames = []
    while (frame := parser.next_frame()) is not None:
        frames.append(frame)
    return frames


def started(params: ApciParameters | None = None) -> ApciSession:
    session = ApciSession(params or ApciParameters(), now=0.0)
    session.receive(STARTDT_ACT, 0.0)
    assert sent_frames(session) == [UFrame(UFunction.STARTDT_CON)]
    assert session.pop_events() == [DataTransferStarted()]
    return session


# ----------------------------------------------------------------- parameters


def test_default_parameters_follow_standard() -> None:
    p = ApciParameters()
    assert (p.k, p.w, p.t0, p.t1, p.t2, p.t3) == (12, 8, 30, 15, 10, 20)
    assert not p.w_exceeds_recommendation


@pytest.mark.parametrize(
    "kwargs",
    [
        {"k": 0},
        {"w": 32768},
        {"t0": 0},
        {"t1": 256},
        {"t3": 0.5},
        {"t3": 48 * 3600 + 1},
        {"t1": 10, "t2": 10},
    ],
)
def test_invalid_parameters(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="must be"):
        ApciParameters(**kwargs)  # type: ignore[arg-type]


def test_w_recommendation() -> None:
    assert ApciParameters(k=12, w=9).w_exceeds_recommendation


# -------------------------------------------------------- STARTDT / STOPDT


def test_send_requires_startdt() -> None:
    session = ApciSession(ApciParameters(), 0.0)
    assert session.state is DataTransferState.STOPPED
    with pytest.raises(NotStartedError):
        session.send_asdu(ASDU, 0.0)


def test_repeated_startdt_is_confirmed_once_started() -> None:
    session = started()
    session.receive(STARTDT_ACT, 1.0)
    assert sent_frames(session) == [UFrame(UFunction.STARTDT_CON)]
    assert session.pop_events() == []


def test_stopdt_in_stopped_state_is_confirmed() -> None:
    session = ApciSession(ApciParameters(), 0.0)
    session.receive(STOPDT_ACT, 0.0)
    assert sent_frames(session) == [UFrame(UFunction.STOPDT_CON)]


def test_stopdt_waits_for_outstanding_acknowledgements() -> None:
    session = started()
    session.send_asdu(ASDU, 1.0)
    session.send_asdu(ASDU, 1.0)
    sent_frames(session)

    session.receive(STOPDT_ACT, 2.0)
    assert session.state is DataTransferState.PENDING_STOP
    assert sent_frames(session) == []  # no STOPDT con while frames are unacked
    with pytest.raises(NotStartedError):
        session.send_asdu(ASDU, 2.0)
    session.receive(STOPDT_ACT, 2.5)  # repeated act while pending
    assert sent_frames(session) == []

    session.receive(encode(SFrame(1)), 3.0)
    assert sent_frames(session) == []
    session.receive(encode(SFrame(2)), 3.0)
    assert sent_frames(session) == [UFrame(UFunction.STOPDT_CON)]
    assert session.state is DataTransferState.STOPPED
    assert session.pop_events() == [DataTransferStopped(())]


def test_stopdt_acknowledges_received_frames_first() -> None:
    session = started()
    session.receive(encode(IFrame(0, 0, ASDU)), 1.0)
    session.pop_events()
    session.receive(STOPDT_ACT, 1.0)
    assert sent_frames(session) == [SFrame(1), UFrame(UFunction.STOPDT_CON)]


def test_stopdt_returns_unsent_queue() -> None:
    session = started(ApciParameters(k=1, w=1))
    session.send_asdu(b"\x01", 0.0)
    session.send_asdu(b"\x02", 0.0)  # waits for window
    sent_frames(session)
    session.receive(STOPDT_ACT, 0.0)
    session.receive(encode(SFrame(1)), 0.0)
    assert session.pop_events() == [DataTransferStopped((b"\x02",))]
    assert session.pending_asdus() == []


def test_i_frame_while_stopped_closes() -> None:
    session = ApciSession(ApciParameters(), 0.0)
    session.receive(encode(IFrame(0, 0, ASDU)), 0.0)
    assert session.closed
    assert "stopped" in (session.close_reason or "")


@pytest.mark.parametrize("function", [UFunction.STARTDT_CON, UFunction.STOPDT_CON])
def test_unexpected_confirmation_closes(function: UFunction) -> None:
    session = ApciSession(ApciParameters(), 0.0)
    session.receive(encode(UFrame(function)), 0.0)
    assert session.closed


def test_force_stop() -> None:
    session = started(ApciParameters(k=1))
    session.send_asdu(b"\x01", 0.0)
    session.send_asdu(b"\x02", 0.0)
    session.force_stop()
    assert session.state is DataTransferState.STOPPED
    assert session.pop_events() == [DataTransferStopped((b"\x02",))]
    # Unacknowledged frame stays valid for a late acknowledgement.
    assert session.pending_asdus() == [b"\x01"]
    session.receive(encode(SFrame(1)), 1.0)
    assert not session.closed
    assert session.pending_asdus() == []
    session.force_stop()  # no-op when stopped
    assert session.pop_events() == []


# ------------------------------------------------------- sequence numbers


def test_send_sequence_numbers_and_piggybacked_ack() -> None:
    session = started()
    session.receive(encode(IFrame(0, 0, ASDU)), 1.0)
    assert session.pop_events() == [AsduReceived(ASDU)]
    session.send_asdu(ASDU, 1.0)
    session.send_asdu(ASDU, 1.0)
    assert sent_frames(session) == [IFrame(0, 1, ASDU), IFrame(1, 1, ASDU)]
    assert session.unacknowledged == 2
    session.receive(encode(SFrame(2)), 2.0)
    assert session.unacknowledged == 0


def test_receive_sequence_error_closes() -> None:
    session = started()
    session.receive(encode(IFrame(1, 0, ASDU)), 1.0)
    assert session.closed
    assert "sequence error" in (session.close_reason or "")


@pytest.mark.parametrize("bad_nr", [1, 3, 32767])
def test_invalid_receive_sequence_number_closes(bad_nr: int) -> None:
    session = started()
    if bad_nr == 3:
        for _ in range(2):
            session.send_asdu(ASDU, 0.0)
    session.receive(encode(SFrame(bad_nr)), 1.0)
    assert session.closed
    assert "invalid N(R)" in (session.close_reason or "")


def test_invalid_nr_in_i_frame_closes() -> None:
    session = started()
    session.receive(encode(IFrame(0, 5, ASDU)), 1.0)
    assert session.closed
    assert session.pop_events() == []


def test_sequence_numbers_wrap_around() -> None:
    session = started(ApciParameters(k=32767, w=32767, t1=255, t2=254))
    total = SEQ_MODULO + 5
    for i in range(total):
        session.receive(encode(IFrame(i % SEQ_MODULO, 0, ASDU)), 0.0)
    assert not session.closed
    assert len(session.pop_events()) == total
    session.data_to_send()

    for _ in range(total):
        session.send_asdu(ASDU, 0.0)
        session.receive(encode(SFrame(session._seq.vs)), 0.0)
    assert not session.closed
    assert session._seq.vs == total % SEQ_MODULO
    assert session.unacknowledged == 0


# ------------------------------------------------------- flow control k / w


def test_k_window_limits_unacknowledged_frames() -> None:
    session = started(ApciParameters(k=3, w=2))
    for i in range(5):
        session.send_asdu(bytes([i + 1]), 0.0)
    assert [f.send_seq for f in sent_frames(session)] == [0, 1, 2]  # type: ignore[union-attr]
    assert session.queued == 2
    assert session.pending_asdus() == [b"\x01", b"\x02", b"\x03", b"\x04", b"\x05"]

    session.receive(encode(SFrame(2)), 1.0)
    assert [f.send_seq for f in sent_frames(session)] == [3, 4]  # type: ignore[union-attr]
    assert session.queued == 0


def test_w_triggers_acknowledgement() -> None:
    session = started(ApciParameters(k=12, w=3))
    for i in range(3):
        session.receive(encode(IFrame(i, 0, ASDU)), 0.0)
        expected = [SFrame(3)] if i == 2 else []
        assert sent_frames(session) == expected


# ----------------------------------------------------------------- timers


def test_t2_sends_acknowledgement() -> None:
    session = started()
    session.receive(encode(IFrame(0, 0, ASDU)), 100.0)
    assert session.next_deadline() == 110.0  # t2
    session.tick(109.9)
    assert sent_frames(session) == []
    session.tick(110.0)
    assert sent_frames(session) == [SFrame(1)]


def test_t1_expires_for_unacknowledged_i_frame() -> None:
    session = started()
    session.send_asdu(ASDU, 5.0)
    assert session.next_deadline() == 20.0
    session.tick(19.9)
    assert not session.closed
    session.tick(20.0)
    assert session.closed
    assert "t1 expired" in (session.close_reason or "")
    assert session.pending_asdus() == [ASDU]
    assert session.next_deadline() is None


def test_t3_sends_testfr_and_t1_closes_without_confirmation() -> None:
    session = ApciSession(ApciParameters(), now=0.0)
    assert session.next_deadline() == 20.0
    session.tick(20.0)
    assert sent_frames(session) == [UFrame(UFunction.TESTFR_ACT)]
    session.tick(25.0)  # no second TESTFR while one is outstanding
    assert sent_frames(session) == []
    session.tick(35.0)
    assert session.closed
    assert "TESTFR" in (session.close_reason or "")


def test_t3_testfr_confirmed() -> None:
    session = ApciSession(ApciParameters(), now=0.0)
    session.tick(20.0)
    sent_frames(session)
    session.receive(TESTFR_CON, 21.0)
    session.tick(36.0)
    assert not session.closed


def test_received_data_restarts_t3() -> None:
    session = ApciSession(ApciParameters(), now=0.0)
    session.receive(TESTFR_ACT, 15.0)
    assert sent_frames(session) == [UFrame(UFunction.TESTFR_CON)]
    session.tick(20.0)
    assert sent_frames(session) == []
    assert session.next_deadline() == 35.0


# ------------------------------------------------------------ closed state


def test_closed_session_rejects_use() -> None:
    session = started()
    session.receive(b"\x00garbage", 1.0)
    assert session.closed
    assert "invalid frame" in (session.close_reason or "")
    with pytest.raises(ConnectionClosedError):
        session.send_asdu(ASDU, 1.0)
    session.receive(STARTDT_ACT, 1.0)  # ignored
    session.tick(100.0)
    session.force_stop()
    session.close("again")
    assert "invalid frame" in (session.close_reason or "")
    assert sent_frames(session) == []


def test_send_asdu_rejects_invalid_length() -> None:
    session = started()
    with pytest.raises(ValueError, match="ASDU length"):
        session.send_asdu(b"", 0.0)

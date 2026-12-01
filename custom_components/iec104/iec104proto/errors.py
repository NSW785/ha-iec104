"""Exceptions raised by the protocol stack."""

from __future__ import annotations


class Iec104Error(Exception):
    """Base class for all errors raised by ``iec104proto``."""


class DecodeError(Iec104Error):
    """Received bytes do not form a valid frame or ASDU.

    Decoders raise only this exception for malformed input, never
    ``IndexError``, ``ValueError`` or similar.
    """


class ProtocolError(Iec104Error):
    """A peer violated the protocol procedures (for example a sequence error)."""


class NotStartedError(Iec104Error):
    """Data transfer is not started (STARTDT) on this connection."""


class ConnectionClosedError(Iec104Error):
    """The connection is closed."""

"""Placeholders of the missing-entities repair issue."""

from __future__ import annotations

from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.issues import MAX_LISTED, missing_placeholders


def test_long_lists_are_shortened() -> None:
    missing = [f"sensor.s{index:02}" for index in range(MAX_LISTED + 3)]
    points = [Datapoint(i + 1, "M_ME_NC_1", e) for i, e in enumerate(missing)]
    placeholders = missing_placeholders("Server", points, missing)
    lines = placeholders["entities"].splitlines()
    assert len(lines) == MAX_LISTED + 1
    assert lines[-1] == "- … (+3)"
    assert placeholders["count"] == str(MAX_LISTED + 3)
    assert placeholders["title"] == "Server"

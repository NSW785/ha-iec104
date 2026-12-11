"""The port check of the config flow binds like the server."""

from __future__ import annotations

import socket
from unittest.mock import patch

import pytest

from custom_components.iec104.config_flow import probe_listen

pytestmark = pytest.mark.usefixtures("socket_enabled")


def wildcard_server() -> socket.socket:
    """Listen on all addresses of a free port, like a running server."""
    if socket.has_dualstack_ipv6():
        return socket.create_server(
            ("", 0), family=socket.AF_INET6, dualstack_ipv6=True
        )
    return socket.create_server(("", 0))


def test_specific_host() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with pytest.raises(OSError):  # noqa: PT011
            probe_listen("127.0.0.1", port)
    probe_listen("127.0.0.1", port)


def test_all_addresses() -> None:
    with wildcard_server() as server:
        port = server.getsockname()[1]
        with pytest.raises(OSError):  # noqa: PT011
            probe_listen(None, port)
    probe_listen(None, port)


def test_unknown_host() -> None:
    # DNS is blocked in the Home Assistant test environment: simulate it.
    with (
        patch("socket.getaddrinfo", side_effect=socket.gaierror("unknown")),
        pytest.raises(socket.gaierror),
    ):
        probe_listen("host.invalid", 2404)

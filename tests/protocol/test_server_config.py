"""Socket-free tests for server configuration and group assignment."""

from __future__ import annotations

import pytest

from iec104proto.server import (
    Iec104Server,
    RedundancyGroupConfig,
    ServerConfig,
    parse_networks,
)


def test_parse_networks() -> None:
    nets = parse_networks(["192.168.1.10", "10.0.0.0/8", "fd00::/8"])
    assert [str(n) for n in nets] == ["192.168.1.10/32", "10.0.0.0/8", "fd00::/8"]
    with pytest.raises(ValueError, match="does not appear"):
        parse_networks(["not-an-ip"])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"port": -1},
        {"port": 70000},
        {"max_connections": 0},
        {
            "redundancy_groups": (
                RedundancyGroupConfig("a"),
                RedundancyGroupConfig("a"),
            )
        },
    ],
)
def test_invalid_server_config(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="must"):
        ServerConfig(**kwargs)  # type: ignore[arg-type]


def test_group_assignment() -> None:
    server = Iec104Server(
        ServerConfig(
            redundancy_groups=(
                RedundancyGroupConfig("catch_all"),
                RedundancyGroupConfig("scada_a", parse_networks(["10.1.0.0/16"])),
                RedundancyGroupConfig("scada_b", parse_networks(["10.2.0.0/16"])),
            )
        )
    )
    assert server.group_for("10.1.2.3").name == "scada_a"  # type: ignore[union-attr]
    assert server.group_for("10.2.2.3").name == "scada_b"  # type: ignore[union-attr]
    # IPv4-mapped IPv6 addresses (dual-stack sockets) match IPv4 networks.
    assert server.group_for("::ffff:10.2.0.1").name == "scada_b"  # type: ignore[union-attr]
    assert server.group_for("192.168.0.1").name == "catch_all"  # type: ignore[union-attr]
    assert server.group_for("garbage").name == "catch_all"  # type: ignore[union-attr]


def test_default_group_and_unbound_port() -> None:
    server = Iec104Server(ServerConfig(port=2404))
    assert list(server.groups) == ["default"]
    assert server.port == 2404
    assert not server.is_serving
    assert server.connections == []
    assert not server.send_to_group("default", b"\x01")

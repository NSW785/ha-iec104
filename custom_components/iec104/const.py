"""Constants for the IEC 60870-5-104 integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "iec104"

# Config entry keys
CONF_COMMON_ADDRESS: Final = "common_address"

# Defaults
DEFAULT_PORT: Final = 2404
DEFAULT_COMMON_ADDRESS: Final = 1

# Valid ranges.
# Port: any unprivileged or privileged TCP port.
# Common address (CA, 2 octets in IEC 60870-5-104): 0 is "not used" and
# 65535 (0xFFFF) is the global (broadcast) address, so neither may be
# assigned to a station.
MIN_PORT: Final = 1
MAX_PORT: Final = 65535
MIN_COMMON_ADDRESS: Final = 1
MAX_COMMON_ADDRESS: Final = 65534

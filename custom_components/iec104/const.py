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

# Options (connection settings, options flow)
CONF_K: Final = "k"
CONF_W: Final = "w"
CONF_T1: Final = "t1"
CONF_T2: Final = "t2"
CONF_T3: Final = "t3"
CONF_ALLOWED_CLIENTS: Final = "allowed_clients"  # comma separated IPs/CIDRs
CONF_MAX_CONNECTIONS: Final = "max_connections"
CONF_LOCAL_TIME: Final = "local_time"
CONF_END_OF_INIT: Final = "send_end_of_init"
CONF_CLOCK_OFFSET: Final = "apply_clock_offset"
CONF_REJECT_QUALIFIER: Final = "reject_qualifier"
CONF_SELECT_TIMEOUT: Final = "select_timeout"

# Services
SERVICE_IMPORT: Final = "import_datapoints"
SERVICE_EXPORT: Final = "export_datapoints"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_PATH: Final = "path"
ATTR_REPLACE: Final = "replace"

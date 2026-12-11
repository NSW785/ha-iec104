<picture>
  <source media="(prefers-color-scheme: dark)" srcset="custom_components/iec104/brand/dark_logo@2x.png">
  <img alt="IEC 104" src="custom_components/iec104/brand/logo@2x.png" height="96">
</picture>

# IEC 60870-5-104 for Home Assistant

[Deutsch](README.de.md)

This custom integration makes Home Assistant an **IEC 60870-5-104
controlled station** (server). A SCADA system or a control centre connects
over TCP, reads entity states as single points, double points and measured
values, and sends commands and setpoints that call Home Assistant services.

- Pure Python on asyncio, no native dependencies: runs on every Home
  Assistant installation type and architecture.
- Monitoring: station interrogation, spontaneous transmission with deadband,
  cyclic transmission, time tags (CP56Time2a, UTC or local time), event buffer
  while no SCADA is connected.
- Control: single, double and regulating step commands, setpoints
  (normalized, scaled, float), direct execute or select-before-operate,
  return information (cause 11).
- Redundant connections (one active connection per redundancy group),
  client whitelist, connection limit.
- Up to thousands of data points, managed in the UI or imported from YAML/CSV.

Supported type IDs, causes and parameters: [docs/INTEROPERABILITY.md](docs/INTEROPERABILITY.md).

## Use cases

- Show building or plant states from Home Assistant in an existing SCADA
  system: doors, alarms, meters, temperatures.
- Let a control centre switch and set Home Assistant devices: pumps, lights,
  covers, heating setpoints, scenes.
- Couple a site with a Home Assistant installation to the SCADA of a
  utility or facility manager without extra hardware gateways.

## Requirements

- Home Assistant 2026.9 or newer.
- A free TCP port (default 2404) that the SCADA system can reach.

## Installation

**HACS (custom repository):** HACS → ⋮ → Custom repositories → add
`https://github.com/NSW785/ha-iec104` with type *Integration*, install
*IEC 60870-5-104*, restart Home Assistant.

**Manual:** copy `custom_components/iec104` into
`<config>/custom_components/` and restart Home Assistant.

## Setup

1. Settings → Devices & services → Add integration → *IEC 60870-5-104*.
2. Enter the TCP port and the common address (CA, 1–65534).
3. Open **Configure** on the integration to reach the menu. It shows how
   many data points exist and which IOAs are in use.

### Adding entities

**Add entities** lets you pick entities, whole devices or areas. Each entity
gets suitable data points automatically, and commands are linked to their
status point (return information). A preview lists every proposed point with
its type and IOA before anything is saved; choose **Apply**, or **Adjust
individually** to go through one page per point.

| Entity | Monitoring | Command / setpoint |
|---|---|---|
| `binary_sensor`, `device_tracker`, `person` | single point | – |
| `switch`, `light`, `fan`, `input_boolean`, `siren`, `automation` | single point | single command (turn_on/off) |
| `cover`, `valve` | double point | double command (open/close) |
| `button`, `input_button`, `scene`, `script` | – | single command |
| `sensor` with numbers | measured value | – |
| `number`, `input_number` | measured value | setpoint (set_value) |
| `climate`, `water_heater` | measured values of the current and the target temperature | setpoint (set_temperature) |
| dimmable `light` (optional) | + brightness in % | + setpoint (brightness_pct) |

Other entities (for example text sensors or locks) are listed as not
supported. **Add single data point (expert)** maps any entity with any type,
for example a regulating step command or an attribute.

IOAs come from the **address and default settings**: new status points
start at 1, measured values at 10001, commands at 20001 and setpoints at
30001; each gets the next free address of its range. There you also choose
the format of measured values (floating point by default; scaled or
normalized) and whether changes are sent with time tag (default: on). If a
range is full, the preview marks the IOA with ⚠️.

### Editing and removing

**Edit entity or data point** shows the pages of all points of an entity, or
of a single point. Each page shows the IOA, the type and the most important
options; transmission, scaling, execution, services and advanced options are
in collapsible sections. Services are offered as a list of the services of
the entity's domain and checked when saving. If you move a status point to
a new IOA, commands that report back on it follow.

**Remove entities or data points** removes all points of entities, or
single points.

### Other menu entries

- **Connection settings:** bind address, k, w, t1–t3, allowed clients
  (IPs or CIDR networks), maximum connections, time tags in local time,
  end of initialization, clock synchronization offset, rejection of
  commands with a qualifier, select timeout.
- **Show data point list:** a table of all points with type, entity, return
  information and a mark for missing entities (up to 200 rows; export for
  the complete list).
- **Import / export data points** (YAML or CSV, see below).

### Changing the server address

**Reconfigure** on the integration (three-dot menu) changes the TCP port,
the common address and the bind address. A new port is checked before it
is used. The server restarts; connected SCADA systems reconnect.

Changes to data points take effect immediately, without reloading the
integration: connected SCADA systems stay connected. New points are reported
with the next interrogation. Only connection settings reload the integration.

Renamed entities are followed automatically. If a mapped entity is deleted,
a repair issue (Settings → System → Repairs) lets you pick a replacement or
remove its data points.

## Data points

Each data point maps one entity (its state or an attribute) to an
information object address (IOA). IOAs are unique per server.

| Field | Applies to | Meaning |
|---|---|---|
| `ioa` | all | 1 … 16 777 215 |
| `type_id` | all | `M_SP_NA_1`, `M_DP_NA_1`, `M_ME_NA_1`, `M_ME_NB_1`, `M_ME_NC_1` (monitoring) or `C_SC_NA_1`, `C_DC_NA_1`, `C_RC_NA_1`, `C_SE_NA_1`, `C_SE_NB_1`, `C_SE_NC_1` (control) |
| `entity_id` | all | source or target entity |
| `attribute` | monitoring | use this attribute instead of the state |
| `timestamp` | monitoring | send spontaneous changes with time tag (TB/TD/TE/TF type) |
| `scale`, `offset` | measured values, setpoints | IEC value = HA value × scale + offset; setpoints use the inverse |
| `invert` | single/double points, commands | swap ON and OFF |
| `deadband_abs`, `deadband_pct`, `range_min`, `range_max` | measured values | send a change only if it reaches the deadband (in transmitted units; percent of the range) |
| `cyclic_s` | measured values | cyclic transmission interval, 0 = off |
| `select_before_operate` | commands | require select before execute |
| `act_term` | commands | send activation termination after the confirmation |
| `feedback_ioa` | commands | monitoring point whose next change is sent with cause 11 |
| `service_on`, `service_off` | commands | service for ON/HIGHER and OFF/LOWER; empty = default of the domain |
| `service`, `value_key` | setpoints | service and the key of the value in the service data; empty = `set_value` / `set_temperature` |
| `service_data` | commands | additional service data |

**State conversion:** `on`, `open`, `home`, `true` are ON; `off`, `closed`,
`not_home`, `false` are OFF. Covers and valves map to double points:
open = ON, closed = OFF, opening/closing = intermediate, anything else =
indeterminate + invalid. `unavailable` or a missing entity is sent as
invalid (IV), `unknown` as not topical (NT).

**Default services:** `turn_on`/`turn_off`; covers `open_cover`/`close_cover`;
valves `open_valve`/`close_valve`; buttons `press`; scenes and scripts
`turn_on`; regulating step on `input_number`/`counter`:
`increment`/`decrement`; setpoints on `number`/`input_number`: `set_value`,
on `climate`/`water_heater`: `set_temperature`.

The confirmation (ACT_CON) is sent when the service call returns; it is
negative if the service fails, does not exist or takes longer than 30 s.

### Import and export

In the menu, you can upload a file or name one in the Home Assistant
configuration directory; exports are written there. The format follows the
extension (`.yaml`, `.yml`, `.csv`). An import is checked completely first:
if any row is invalid, the first errors are listed and nothing changes.
Otherwise a preview shows how many points are new, changed and removed, and
the import is stored only when you choose **Apply**. The services
`iec104.import_datapoints` and `iec104.export_datapoints` work with paths in
the configuration directory and apply the import directly.

```yaml
datapoints:
  - ioa: 100
    type_id: M_SP_NA_1
    entity_id: binary_sensor.door
    timestamp: true
  - ioa: 200
    type_id: M_ME_NC_1
    entity_id: sensor.transformer_power
    scale: 0.001
    deadband_abs: 0.5
  - ioa: 500
    type_id: C_DC_NA_1
    entity_id: cover.gate
    select_before_operate: true
    feedback_ioa: 201
```

In CSV the header holds the field names; empty cells mean "default" and
`service_data` is a JSON object.

Services (also usable in automations):

```yaml
action: iec104.import_datapoints
data:
  config_entry_id: <entry>
  path: iec104/datapoints.yaml
  replace: true   # false: merge by IOA
```

```yaml
action: iec104.export_datapoints
data:
  config_entry_id: <entry>
  path: iec104/datapoints.csv
```

## Notes for the SCADA configuration

- Interrogation and cyclic data use the types **without** time tag (1, 3, 9,
  11, 13). Points with `timestamp: true` send spontaneous changes with the
  time-tagged type (30, 31, 34, 35, 36). Some SCADA systems match points by
  type; configure such points with the time-tagged type there.
- End of initialization (M_EI_NA_1, cause 0) is sent after the first
  STARTDT of each connection.
- Events that the SCADA has not acknowledged when a connection drops are sent
  again on the next connection, with their original time tag. Duplicates are
  possible.
- Commands with the test bit set are never executed and get a negative
  confirmation.

## How data is updated

The integration is push based. A state change of a mapped entity is sent to
connected SCADA systems at once (spontaneously, cause 3), subject to the
deadband; cyclic points are also sent at their interval. While no SCADA is
connected, events are buffered. Commands from the SCADA call the configured
service directly. The diagnostic entities read the server state every 30
seconds; they cause no network traffic.

## Diagnostics

The integration adds a device per server with diagnostic entities: SCADA
connected, clients, I-frames received/sent, events buffered, buffer
overflows, commands executed/failed, last error (connection or failed
command) and clock deviation (from
clock synchronization). The I-frame counters and the clock deviation are
disabled by default; enable them on the device page if you need them.
*Download diagnostics* on the integration gives the configuration
(addresses redacted) and protocol counters.

## Troubleshooting

- **"The port cannot be used" during setup:** another program (or another
  server entry) listens on that port, or ports below 1024 are not permitted.
  Choose another port, for example 2404 or 2405.
- **The integration shows "Retrying setup":** the port became unavailable
  after a restart. Free the port or change it with *Reconfigure*.
- **The SCADA cannot connect:** check the firewall of the host and, in the
  connection settings, the allowed clients and the maximum number of
  connections. *Last error* shows rejected connections.
- **Values arrive as invalid (IV):** the entity is unavailable, missing or
  does not deliver a number. A missing entity also raises a repair issue.
- **Commands are answered negatively:** *Last error* names the cause, for
  example a service that does not exist or a select timeout. Check the
  services on the data point page.
- For details, enable debug logging for `custom_components.iec104` and
  download the diagnostics.

## Removal

1. Settings → Devices & services → *IEC 60870-5-104* → three-dot menu of
   the server → **Delete**. The server stops, and its stored data points
   are deleted. Export them first if you want to keep them.
2. To remove the integration itself, remove it in HACS (or delete
   `custom_components/iec104`) and restart Home Assistant.

## Known limitations

Not supported: client mode (controlling station), TLS (IEC 62351-3),
integrated totals, bitstrings, step positions, group interrogation, read
command, file transfer, persisting the event buffer across restarts.
Redundancy groups are not configurable in the UI yet (one group). The
measured value of a light's brightness is invalid while the light is off.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md); `dev/docker-compose.yml` starts a
local Home Assistant with test entities. Design and decisions:
[docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md).

## License

MIT

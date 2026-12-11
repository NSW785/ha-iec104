# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-11

User-friendly data point setup and the Home Assistant quality scale (see
docs/SETUP_UX.md and custom_components/iec104/quality_scale.yaml).

### Added

- Reconfigure flow: change TCP port, common address and bind address
  without deleting the server.
- The config flow checks that the TCP port can be used before the server
  is created ("port in use").
- Icons for the diagnostic entities and the services; descriptions for
  every connection setting.
- Entity wizard in the options: pick entities, devices or areas; suitable
  data points are proposed automatically (status point plus linked command,
  measured value plus setpoint, …) and shown in a preview with type and IOA
  before saving. "Adjust individually" goes through one page per point.
- Address and default settings: start IOAs per kind of point (1 / 10001 /
  20001 / 30001), format of measured values (default floating point) and
  time tag for new points (default on). Changing them needs no reload.
- Data point pages with readable type names, collapsible sections and a
  list of the domain's services; services are checked when saving.
- Edit and remove by entity (or single point); moving a status point to a
  new IOA updates the commands that report back on it.
- Renamed entities are followed automatically; the data points keep their IOA.
- Repair issue when mapped entities no longer exist, with a fix flow to pick
  replacement entities or remove the affected data points.
- Import in the options by file upload (or path), with a preview of new,
  changed and removed points before anything is stored.
- Data point list in the options: a table with type, entity, return
  information and missing entities.

### Changed

- The I-frame counters and the clock deviation sensor are disabled by
  default; enable them on the device page if needed.
- Error messages of the services and of the setup are translated.
- Data point changes (options flow, import service) are applied at runtime
  without reloading the integration; connected SCADA systems stay connected.
  New points appear with the next interrogation, changed points send their
  new value spontaneously.

## [0.1.2] - 2026-12-04

### Added

- Logo and icon (light and dark) in `custom_components/iec104/brand/`,
  shown by Home Assistant 2026.x for the integration and in the README.

## [0.1.1] - 2026-12-04

### Fixed

- The *last error* diagnostic sensor (and the diagnostics download) now
  also shows failed commands with their reason, for example a setpoint
  outside the range of the target entity. Before, it showed only
  connection errors.

## [0.1.0] - 2026-12-04

### Added

- Diagnostics and release (M6):
  - Diagnostic entities per server: SCADA connected, clients, I-frames
    received/sent, events buffered, buffer overflows, commands
    executed/failed, last error, clock deviation.
  - Diagnostics download with redacted addresses and data point counts by
    type.
  - Events not acknowledged when a connection stops or drops are resent on
    the next active connection with their original time tag (V-2).
  - Load test with 5000 points over TCP.
  - README in English and German, `docs/INTEROPERABILITY.md`, release
    workflow (zip on tag).

- Configuration and mapping (M5):
  - Data points are stored per entry in `.storage/iec104.<entry_id>.datapoints`
    with schema validation (unique IOAs, valid types, entity IDs,
    services, feedback points).
  - Options flow (menu): connection settings (bind address, k, w,
    t1-t3, allowed clients, maximum connections, local time, end of
    initialization, clock offset, qualifier check, select timeout), add,
    edit and delete data points, import and export.
  - YAML and CSV import/export of the data point list from/to files under
    the configuration directory, as options flow steps and as the
    services `iec104.import_datapoints` (replace or merge by IOA) and
    `iec104.export_datapoints`. An import is applied only if every row is
    valid; otherwise all row errors are reported.
  - Translations (English, German) for the options flow and services.

- Control direction (M4):
  - ASDU codec for C_SC, C_DC, C_RC, C_SE (NA/NB/NC) and their
    time-tagged variants (TA/TB/TC).
  - Station: direct execute and select-before-operate per point (select
    timeout 10 s, deactivation), ACT_CON after the application callback
    returns (negative on error, timeout or invalid value), optional
    ACT_TERM, return information (COT 11) on a linked status point,
    optional rejection of QU/QL != 0 and of outdated time-tagged
    commands. Commands with the test bit set are never executed.
  - CommandBridge: commands and setpoints call Home Assistant services,
    with defaults per domain (turn_on/off, open/close cover and valve,
    press, increment/decrement, set_value, set_temperature) or a
    configured service with extra service data; setpoints apply the
    inverse of scale and offset.

- Monitoring direction (M3):
  - CP56Time2a codec (UTC or local time with SU bit) and a table-driven
    ASDU codec for M_SP/M_DP/M_ME (NA, NB, NC and the time-tagged TB, TD,
    TE, TF variants), M_EI_NA_1, C_IC_NA_1, C_CS_NA_1 and C_TS_TA_1.
  - Controlled station with process image: station interrogation
    (ACT_CON, COT 20 data, ACT_TERM), spontaneous transmission (COT 3)
    with absolute/percent deadband, cyclic transmission (COT 1), event
    buffer per redundancy group with overflow counter, end of
    initialization after the first STARTDT, clock synchronization with
    deviation measurement and optional offset, test command echo.
  - Rejection of unsupported type IDs (COT 44), invalid causes (COT 45),
    unknown common addresses (COT 46) and invalid IOAs (COT 47).
  - StateBridge: entity states and attributes are converted (scale,
    offset, inversion, cover to double point, unavailable/unknown to
    IV/NT) and sent on change. Data points are not configurable yet
    (M5).

- Protocol layer (`iec104proto`, Home Assistant independent):
  - APCI codec for I/S/U frames with strict validation and a stream parser.
  - Sans-I/O session: send/receive sequence numbers (modulo 32768), k/w
    flow control, timers t1/t2/t3, STARTDT/STOPDT (including pending stop
    until all I-frames are acknowledged) and TESTFR.
  - Asyncio connection driver and transport abstraction (TLS-ready).
  - TCP server with client IP whitelist, connection limit and redundancy
    groups (one active connection per group).
- The integration starts the server on setup and stops it on unload;
  setup is retried if the port cannot be bound. Diagnostics include
  server and connection counters (no client IP addresses).
- Mock SCADA client for tests; byte-exact frame vectors and fuzz tests.

- Repository scaffold: integration skeleton with a minimal config flow
  (TCP port, common address), diagnostics, and an empty
  Home Assistant independent protocol package `iec104proto`.
- Tooling: ruff, mypy (strict), pytest with
  pytest-homeassistant-custom-component, pre-commit.
- GitHub Actions: CI (ruff, mypy, pytest with coverage gate), hassfest,
  HACS validation.
- Issue and pull request templates, contributing guide.

# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

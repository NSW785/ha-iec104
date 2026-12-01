# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

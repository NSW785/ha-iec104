# Implementation Plan — `ha-iec104`

Status: **Approved** (2026-12-01).
Related: [DECISIONS.md](DECISIONS.md) (ADR-001 … ADR-006, verification items V-1 … V-7).

## 1. Goal

A HACS custom integration (domain `iec104`). Home Assistant acts as an
IEC 60870-5-104 **controlled station** (server). A SCADA system connects as
the controlling station. The design keeps a later **client mode** and **TLS**
possible.

## 2. Target environment

| Item | Value |
|---|---|
| Home Assistant | ≥ 2026.9.0, tested against the version pinned by the latest `pytest-homeassistant-custom-component` (currently 2026.10.4) |
| Python | 3.14 (HA 2026.11 requires ≥ 3.14.2); protocol module also runs on 3.13 |
| Runtime dependencies | **none** (pure Python, stdlib only); `PyYAML` is already part of HA core |
| Platforms | every HA architecture, since there is no native code |

## 3. Architecture

```
┌──────────────────────── Home Assistant ─────────────────────────┐
│                                                                 │
│  config_flow.py   options_flow (menus)   services.yaml          │
│        │                 │                    │                 │
│        ▼                 ▼                    ▼                 │
│  ┌───────────┐   ┌──────────────┐    ┌────────────────┐         │
│  │ entry     │   │ DatapointStore│◄──►│ mapping_io.py  │ YAML/CSV│
│  │ data/opts │   │ (helpers.storage)  └────────────────┘         │
│  └─────┬─────┘   └──────┬───────┘                               │
│        ▼                ▼                                       │
│  ┌─────────────────────────────────────┐                        │
│  │ hub.py  (Iec104Hub)                 │                        │
│  │  • StateBridge: state_changed →     │ HA states, services    │
│  │    value/quality → station.update() │◄──────────────────────►│
│  │  • CommandBridge: command → service │                        │
│  │  • diagnostics counters             │                        │
│  └─────────────────┬───────────────────┘                        │
│                    │ plain Python API (no HA types)             │
│ ═══════════════════╪═══════ isolation boundary ═════════════════│
│                    ▼                                            │
│  iec104proto/  (HA-independent, mypy --strict)                  │
│   station.py     point image, GI, cyclic, event buffer,         │
│                  command dispatch (DE / SbO), confirmations      │
│   server.py      TCP listener, whitelist, connection limit,     │
│                  redundancy groups                               │
│   session.py     sans-I/O APCI state machine, N(S)/N(R), k/w,    │
│                  t1–t3 (ADR-007)                                 │
│   connection.py  asyncio driver: transport <-> session, timer    │
│   transport.py   Transport interface, TCP impl, (TLS later)     │
│   apci.py        I/S/U frame encode/decode                      │
│   asdu.py        ASDU header, type registry, info objects       │
│   types.py       type IDs, COT, qualifiers (enums)              │
│   cp56.py        CP56Time2a / CP24 encode/decode                │
│   errors.py      decode/protocol exceptions                     │
└─────────────────────────────────────────────────────────────────┘
```

### 3.1 Protocol module (`iec104proto`)

- **Codec:** pure functions `decode_apdu(bytes) -> Apdu` and
  `encode_apdu(Apdu) -> bytes`. Every length and range is checked. Errors
  raise `DecodeError`, never anything else, and fuzz tests confirm this.
- **Connection:** an explicit state machine (`STOPPED`, `STARTED`,
  `PENDING_UNCONFIRMED_STOPPED`, …) with these rules:
  - N(S)/N(R) modulo 32768
  - stop sending at k unacknowledged I-frames
  - send an S-frame after w received I-frames or when t2 expires
  - t1 timeout → close the connection
  - t3 idle → TESTFR act
  - t0 applies to the client side only and is prepared for later client mode
  - an invalid N(R) or an unexpected frame closes the connection
- **Timers:** the session core takes the current time as an argument
  (sans-I/O, ADR-007), so tests drive time deterministically.
- **Station** (`ControlledStation`) holds the process image
  (IOA → current value, quality and timestamp) and these features:
  - general interrogation (COT 7 → COT 20 data → COT 10)
  - spontaneous transmission (COT 3)
  - cyclic transmission (COT 1)
  - an event buffer per redundancy group
  - command handling with select-before-operate state per IOA, plus the
    select timeout
  - negative confirmations and error COTs 44–47
- **Callbacks into HA** are `async` callables passed in at construction
  (`on_command(cmd) -> CommandResult`). The station has no knowledge of HA.
- **Role-neutral layering:** `connection.py` takes a `role` parameter
  (controlled or controlling). Only the controlled-station logic is
  implemented now. A future `client.py` reuses APCI, connection and codec.

### 3.2 Home Assistant layer

| File | Responsibility |
|---|---|
| `__init__.py` | setup/unload entry, create hub, register services |
| `hub.py` | lifecycle of server and station; StateBridge; CommandBridge |
| `datapoints.py` | dataclasses + `probatio` schema for a data point (HA ≥ 2026.9 replaced voluptuous with probatio); validation |
| `store.py` | `DatapointStore` built on `helpers.storage.Store`, with migrations |
| `converters.py` | entity state ↔ IEC value + quality (scaling, offset, inversion, cover/DP mapping) |
| `commands.py` | IEC command or setpoint → HA service call (service mapping table) |
| `mapping_io.py` | YAML/CSV import and export with row-level error report |
| `config_flow.py` | config flow (port, CA, timers, k/w, whitelist, clients, time base) + options flow |
| `sensor.py`, `binary_sensor.py` | diagnostic entities |
| `diagnostics.py` | config entry diagnostics (redacted) |
| `services.yaml` | `iec104.import_datapoints`, `iec104.export_datapoints`, `iec104.send_gi_snapshot` (debug) |

**Data point model (one row):**

| Field | Example | Notes |
|---|---|---|
| `ioa` | 1001 | unique, 1 … 16 777 215 |
| `direction` | `monitor` / `command` / `setpoint` | |
| `type_id` | `M_ME_NC_1` | the time-tagged variant is derived from `timestamp` |
| `entity_id` | `sensor.trafo_power` | source or target |
| `attribute` | `current_temperature` | optional: use an attribute instead of the state |
| `timestamp` | true | monitoring direction only |
| `deadband_abs` / `deadband_pct` / `range_min` / `range_max` | 0.5 | |
| `scale` / `offset` | 0.001 / 0 | IEC = HA × scale + offset (inverse for setpoints) |
| `invert` | false | single and double points |
| `cyclic_s` | 0 | 0 = off |
| `mode` | `direct` / `sbo` | commands and setpoints |
| `service_on` / `service_off` / `service` | `cover.open_cover` | with optional `service_data` |
| `act_term` | true | |
| `feedback_ioa` | 1 | status point for COT 11 |
| `redundancy` and similar | — | entry-level, not per point |

**Options flow (menu-based, suitable for large lists):** connection
settings · add point · edit point (search by IOA or entity) · delete point ·
import (file upload *or* path under `/config`) · export (writes a file under
`/config` and shows the path).
*To verify:* whether `selector.FileSelector` behaves in options flows as it
does in config flows in HA 2026.x. If not, fall back to a path under
`/config`.

**Diagnostic entities (per entry):**
- `binary_sensor` *Connected* (≥ 1 client with STARTDT)
- `sensor` *Clients*
- `sensor` *I-frames rx/tx*
- `sensor` *Events buffered* and *Buffer overflows*
- `sensor` *Last error* (text) and *Clock deviation* (from C_CS)

### 3.3 Supported type IDs v0.1

| Direction | Type IDs |
|---|---|
| Monitoring | 1 M_SP_NA_1, 3 M_DP_NA_1, 9 M_ME_NA_1, 11 M_ME_NB_1, 13 M_ME_NC_1, 30 M_SP_TB_1, 31 M_DP_TB_1, 34 M_ME_TD_1, 35 M_ME_TE_1, 36 M_ME_TF_1, 70 M_EI_NA_1 |
| Control | 45 C_SC_NA_1, 46 C_DC_NA_1, 47 C_RC_NA_1, 48 C_SE_NA_1, 49 C_SE_NB_1, 50 C_SE_NC_1, 58 C_SC_TA_1, 59 C_DC_TA_1, 60 C_RC_TA_1, 61 C_SE_TA_1, 62 C_SE_TB_1, 63 C_SE_TC_1 |
| System | 100 C_IC_NA_1, 103 C_CS_NA_1, 107 C_TS_TA_1 |
| Anything else | answered with COT 44 (unknown type ID), P/N = 1 |

## 4. Repository layout

```
ha-iec104/
├─ custom_components/iec104/
│  ├─ __init__.py  manifest.json  const.py  config_flow.py  diagnostics.py
│  ├─ hub.py  datapoints.py  store.py  converters.py  commands.py  mapping_io.py
│  ├─ sensor.py  binary_sensor.py  services.yaml  strings.json  icons.json
│  ├─ translations/{de,en}.json
│  └─ iec104proto/  (see 3.1, incl. py.typed)
├─ tests/
│  ├─ protocol/   codec vectors, connection/timer, station, fuzz, isolation
│  ├─ ha/         config flow, options flow, hub, services, diagnostics
│  └─ integration/ mock_scada.py + end-to-end scenarios
├─ docs/  PLAN.md  DECISIONS.md  INTEROPERABILITY.md
├─ .github/  workflows/{ci,hacs,hassfest,release}.yml  ISSUE_TEMPLATE/  PULL_REQUEST_TEMPLATE.md
├─ README.md (EN)  README.de.md (DE)  CHANGELOG.md  CONTRIBUTING.md  LICENSE
├─ hacs.json  pyproject.toml  .pre-commit-config.yaml  .gitignore
```

Tooling is configured in `pyproject.toml` (ruff, mypy, pytest, coverage).
Dev dependencies are pinned in `requirements_test.txt`, with
`pytest-homeassistant-custom-component` (latest, currently pinning HA 2026.10.4).

## 5. Test strategy

| Level | Content |
|---|---|
| Codec unit | byte-exact vectors for every type ID (encode and decode, round trip); CP56Time2a edge cases (midnight, year, SU, IV); invalid lengths and values |
| Connection unit | k/w window, wrap-around at 32767, t1/t2/t3 with explicit timestamps (sans-I/O), STARTDT/STOPDT/TESTFR, invalid N(R) → close |
| Station unit | GI sequence, deadband, cyclic, event buffer and overflow, SbO (select, execute, timeout, deactivate), COT 44–47 |
| Robustness | random, truncated and oversized frames (hypothesis-style generator built on stdlib `random` with a fixed seed): never an unhandled exception, connection closed cleanly |
| HA tests | config flow and options flow, store migrations, converters, service mapping, diagnostics, unload/reload |
| Integration | `mock_scada.py` (our own asyncio client) against the real HA setup: STARTDT → GI → state change → spontaneous → command → service called → ACT_CON/ACT_TERM |
| Interop (optional job) | `c104` client on Python 3.13 against the stand-alone protocol module (dev only, see ADR-001) |

Coverage gate: `iec104proto` ≥ 85 % (fails CI).

## 6. CI (GitHub Actions)

- `ci.yml`: ruff check and format, mypy (strict for `iec104proto`), pytest
  with coverage
- `hassfest.yml`: `home-assistant/actions/hassfest`
- `hacs.yml`: `hacs/action` (category `integration`)
- `release.yml`: on tag `v*.*.*` → GitHub release with a zip (HACS
  `zip_release` is optional; default is a plain repository release)

## 7. Milestones

Each milestone has its own feature branch, Conventional Commits, one PR to
`main` (you merge), a CHANGELOG entry, and a short summary to you covering
what is done, how it was tested, what is open, and how to test it yourself.

| # | Branch | Content | Done when |
|---|---|---|---|
| **M1** | `chore/scaffold` | create repo (`gh repo create RollendeTonne/ha-iec104 --private`), skeleton, manifest, hacs.json, minimal config flow (port, CA), pyproject, pre-commit, CI workflows, issue templates, CONTRIBUTING, LICENSE, CHANGELOG | CI green (ruff, mypy, pytest, hassfest, HACS); integration loads in HA test harness |
| **M2** | `feat/protocol-apci` | `iec104proto`: apci, sans-I/O session (sequence numbers, k/w, t1–t3), connection driver, transport, server (whitelist, max clients, redundancy groups); HA starts the server | codec vectors and timer tests green; mock client can connect, STARTDT/TESTFR/STOPDT work; coverage ≥ 85 % |
| **M3** | `feat/monitoring` | cp56 time codec, ASDU codec for the monitoring types, station process image, GI, spontaneous, cyclic, deadband, quality mapping, M_EI, C_CS, C_TS; StateBridge in HA | integration test: GI returns all points; state change → COT 3 frame with correct bytes |
| **M4** | `feat/control` | command and setpoint codec, DE/SbO, select timeout, ACT_CON/ACT_TERM/negative, COT 44–47, CommandBridge and service mapping, feedback COT 11 | integration test: every command type reaches the correct HA service; error paths verified |
| **M5** | `feat/config-mapping` | full config/options flow, DatapointStore, YAML/CSV import and export (services + UI), validation report, translations de/en | config flow tests; import/export round trip of a 5000-point list |
| **M6** | `feat/diagnostics-release` | diagnostic entities, diagnostics platform, event buffer with resend after reconnect (V-2), README EN/DE, INTEROPERABILITY.md (clause 9 list), load test, release **v0.1.0** | all CI green; tag `v0.1.0`; HACS installable as a custom repository |

## 8. Out of scope for v0.1 (prepared, not built)

- Client mode (controlling station)
- TLS / IEC 62351-3
- M_IT (counters), M_BO, M_ST, group interrogation, C_RD
- Persisting the event buffer across HA restarts
- Multiple CAs per entry (use several config entries instead, each on its own port)

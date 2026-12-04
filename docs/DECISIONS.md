# Architecture Decision Records

Status values: **Proposed** (awaiting approval), **Accepted**, **Superseded**.

---

## ADR-001: Protocol stack — own asyncio implementation instead of `c104`

**Status:** Accepted (2026-12-01)

### Context

The integration needs an IEC 60870-5-104 *controlled station* (server) that
runs inside the Home Assistant event loop, installs on every Home Assistant OS
architecture, and can later be extended with a client mode and TLS
(IEC 62351-3). The candidate libraries were evaluated against four criteria:
license, asyncio compatibility, installability on HA OS, and maintenance.

### Facts gathered (PyPI JSON API, queried 2026-12-01)

| Criterion | `c104` (Fraunhofer FIT, wraps lib60870-C) | Requirement |
|---|---|---|
| Latest version | 2.2.1, uploaded 2025-04-23 | actively maintained |
| License | **GPLv3** (lib60870-C: GPLv3 or commercial license from MZ Automation) | MIT for this repo |
| CPython wheels | cp37 … **cp313** only, **no cp314** | HA 2026.11.3 declares `requires_python >=3.14.2` |
| Linux wheel tags | `manylinux` (glibc) x86_64 / aarch64 only | HA OS core container is **Alpine (musl)** → needs `musllinux` wheels |
| Other platforms | win_amd64 | — |
| Concurrency model | own C threads, Python callbacks called from foreign threads | asyncio in HA event loop |

Other Python projects found:

- `Ebolon/iec104` — pure Python, but built on Tornado instead of asyncio; no
  sign of maintenance or packaging for current Python.
- `Atrabilis/iec104_client` — client only.
- `iec104-protocol`, `pyiec104` — ctypes or C wrappers with the same
  native-build problems.

### Consequences of using `c104`

1. **Not installable on current HA:** there is no cp314 wheel and no musllinux
   wheel. HA would fall back to building from the sdist (C/C++ with a CMake
   toolchain) inside the container, which is not possible on HA OS.
2. **License:** linking a GPLv3 library would effectively require GPLv3 for
   the integration and conflict with the intended MIT license.
3. **Threading bridge:** every callback would have to be marshalled into the
   event loop with `loop.call_soon_threadsafe`. Blocking callbacks that wait
   for a command result would need extra futures and locking.
4. Low release cadence: the last release is about 19 months old.

### Decision

Implement the protocol stack ourselves in **pure Python on asyncio**, as a
self-contained subpackage without any Home Assistant imports:
`custom_components/iec104/iec104proto/`.

- No native dependencies, so it runs on every HA architecture.
- MIT-licensed.
- Written from the standard (IEC 60870-5-101/-104), **not** derived from GPL
  code. Contributors must not copy code from lib60870 or `c104`.
- The scope stays limited to the type IDs required by this project
  (see PLAN.md). The codec is table-driven, so more type IDs can be added
  later.

### Mitigation of the risk of an own implementation

- Byte-exact test vectors for every supported type ID, partly taken from the
  standard's examples and partly cross-checked against an independent
  implementation (see next point).
- **Interop tests (optional CI job, test-only dependency):** `c104` on Python
  3.13 acts as a *client* against our server. It is a dev-only tool, never
  shipped or imported by the integration, so the GPL does not affect the
  distributed code.
  *To verify:* run this past whoever handles license compliance at your
  organisation if they want to approve GPL test tools.
- Fuzz-style robustness tests (random or truncated frames) on the decoder.

### Future option

If the subpackage proves stable, it can be published separately to PyPI
(for example as `iec104-asyncio`) and listed in `manifest.json` →
`requirements`. The HA-independent design keeps this a packaging change only.

---

## ADR-002: License

**Status:** Accepted (2026-12-01). **MIT**, which ADR-001 makes possible because no GPL
dependency ships with the integration.

---

## ADR-003: Protocol module shipped inside the integration (vendored subpackage)

**Status:** Accepted (2026-12-01)

HACS installs only the `custom_components/iec104/` folder. A separate PyPI
package would add a release pipeline from day one. The protocol stack
therefore lives in `custom_components/iec104/iec104proto/`.

- A test (`tests/protocol/test_isolation.py`) fails if any module in
  `iec104proto` imports `homeassistant` or the parent package.
- `mypy --strict` and the ≥ 85 % coverage gate apply to this subpackage.

---

## ADR-004: Storage of the data point list

**Status:** Accepted (2026-12-01)

Lists may contain thousands of points. Storing them in `ConfigEntry.options`
would rewrite the whole entry on every change and bloat
`core.config_entries`. Instead:

- **Connection parameters** (port, CA, timers, whitelist, …) live in
  `entry.data` and `entry.options`.
- **Data points** live in a `homeassistant.helpers.storage.Store`
  (`.storage/iec104.<entry_id>.datapoints`), with a schema version for
  migrations.
- The options flow, import and export services all edit this store. The
  integration reloads affected parts without a restart.

---

## ADR-005: Transport abstraction for later TLS

**Status:** Accepted (2026-12-01)

The protocol connection works on an abstract `Transport` interface (based on
an `asyncio.Protocol`/`StreamReader`-style API). The server receives an
optional `ssl.SSLContext`. For TLS in v0.1 it stays `None` and is not exposed
in the UI. IEC 62351-3 specifics (certificate handling, renegotiation, port
19998) are **not** implemented yet.
*To verify later:* the details of IEC 62351-3 Ed.2 regarding session
resumption and renegotiation before TLS is enabled.

---

## ADR-006: Defaults for open protocol questions

**Status:** Accepted (2026-12-01). Confirmed by the user on 2026-12-01 ("take your
proposals as default"). Items marked † had no proposal; the default here is
my choice and needs your confirmation.

| # | Topic | Default | Configurable |
|---|---|---|---|
| 1 | Target SCADA system | generic; no vendor-specific behaviour † | — |
| 2 | Minimum HA version | 2026.9.0 (current 2026.11 minus 2) | — |
| 3 | Test tools | own mock client + optional `c104` interop job; QTester104 for manual tests † | — |
| 4 | CA | one CA per config entry | yes |
| 5 | IOA ranges | free assignment 1…16 777 215, unique per entry; IOA 0 reserved † | — |
| 6 | Originator address | mirrored in responses, not filtered | — |
| 7 | Measured value types | NA / NB / NC and TD / TE / TF selectable per point | per point |
| 8 | M_IT, M_BO, M_ST, group interrogation, C_RD | not in v0.1; group interrogation QOI 21–36 is answered negatively † (see V-4) | — |
| 9 | M_EI_NA_1 after start | sent once on first STARTDT per connection (COI = 0 "local power on") | on/off |
| 10 | Time base | UTC, SU bit 0; local time option sets SU from HA time zone | yes |
| 11 | C_CS_NA_1 | positive ACT_CON; deviation exposed as a diagnostic sensor; optional offset applied to outgoing timestamps | offset on/off |
| 12 | Command confirmation | ACT_CON after the HA service call returns; negative ACT_CON if it raises; ACT_TERM after ACT_CON | ACT_TERM per point |
| 13 | Execution mode | per point: direct or select-before-operate; select timeout 10 s | per point |
| 14 | Qualifier QU | accepted and ignored, logged at debug level † | option "reject QU ≠ 0" |
| 15 | Return information | spontaneous message with COT 11 (remote) for the linked status point after a command | per point (link) |
| 16 | Concurrent clients | max. 2 † | yes |
| 17 | Redundancy | redundancy groups (only one STARTDT-active connection per group); default: 1 group | yes |
| 18 | Event buffer | per redundancy group, 1000 events, oldest dropped on overflow, overflow counted in diagnostics | size |
| 19 | Number of points | designed and load-tested for 5000 points † | — |
| 20 | Deadband / cyclic | absolute and/or percent of a range per point; cyclic interval per point (0 = off) | per point |
| 21 | Cover → double point | open = 10 (ON), closed = 01 (OFF), opening/closing = 00 (intermediate), unknown = 11 (indeterminate) + IV | inversion per point |
| 22 | Quality mapping | `unavailable` → IV; `unknown` → NT; entity missing → IV † | yes |
| 23 | Repository | `NSW785/ha-iec104` (until 2026-12: `RollendeTonne/ha-iec104`), private; I open PRs, **you merge** † | — |

---

## ADR-007: Sans-I/O session core

**Status:** Accepted (2026-12-01, M2)

The APCI procedures (sequence numbers, k/w, t1-t3, STARTDT/STOPDT/TESTFR)
live in `session.ApciSession`, which performs no I/O and reads no clock:
every method takes the current monotonic time `now`. A thin asyncio driver
(`connection.Connection`) feeds socket data in, writes output and
schedules a single `loop.call_at` timer at `next_deadline()`.

- Timer and sequence logic is tested deterministically without sleeping
  (planned `clock.py` is not needed).
- The same core can serve the controlling-station role later.

---

## ADR-008: Two mypy passes

**Status:** Accepted (2026-12-01, M2)

The isolated protocol tests import the package as top-level `iec104proto`,
while Home Assistant imports it as `custom_components.iec104.iec104proto`.
mypy refuses to check one file under two module names, so
`script/typecheck.py` runs mypy twice (integration + HA tests, then
protocol tests). CI and pre-commit use the script.

---

## Points to verify against the standard text

I am not fully certain of these details. I will not hard-code them silently.
Each is either configurable or marked in the code with a `# VERIFY:` comment
until it is checked against IEC 60870-5-104 / -101 (Ed.2).

| ID | Topic | Current assumption | How to verify |
|---|---|---|---|
| V-1 | Redundancy groups (104 Ed.2): exact behaviour when a second connection of a group sends STARTDT while another one is active | STARTDT is confirmed; the previously active connection is switched to "stopped" without STOPDT | standard text, clause 10; interop test with the SCADA system |
| V-2 | Unacknowledged I-frames on connection loss: resend on the next connection or drop? | events not acknowledged by N(R) go back into the event buffer and are resent with their original timestamp — **implemented in M6** (`ControlledStation._requeue`, `tests/protocol/test_load.py`) | standard text and SCADA documentation |
| V-3 | Time-tagged commands (C_xx_TA_1): rejection of commands that are too old | a configurable max age (default 0 = no check); rejected commands get no response and are logged | standard: "system-specific parameter" for command delay |
| V-4 | Response to group interrogation (QOI 21–36) when unsupported | ACT_CON with P/N = 1 (negative) | standard text and SCADA behaviour |
| V-5 | C_CS_NA_1 response: echo of the received time or the station's time in ACT_CON | echo of the received time | standard Ed.2 clause 7.4.x (text) |
| V-6 | Behaviour when a COT/type ID combination is invalid for a known type ID (for example C_SC_NA_1 with COT 3) | respond with COT 45 (unknown cause) mirrored, P/N = 1 | standard text |
| V-7 | Normalized value range and conversion | −1 … +1 − 2⁻¹⁵, 16-bit two's complement, saturate and set OV on overflow | standard -101 clause 7.2.6.6 |
| V-8 | I-frame received while data transfer is STOPPED | connection is closed (protocol violation) | 104 Ed.2 state diagram of the controlled station |
| V-9 | STARTDT con / STOPDT con received by the controlled station | connection is closed (protocol violation) | 104 Ed.2 state diagram |
| V-10 | Parameter ranges | k, w: 1-32767; t0-t2: 1-255 s; t3: 1 s - 48 h; t2 < t1 enforced; w > 2/3 k only flagged | parameter table, clause 9.6 |
| V-11 | STOPDT act while I-frames we received are unacknowledged | an S-frame is sent right before STOPDT con | 104 Ed.2 clause 5.3 |
| V-12 | C_IC_NA_1 deactivation | the whole GI is queued at once, so DEACT is always answered with negative DEACT_CON | standard text, clause 7.4.x of -101 |
| V-13 | Malformed ASDU (too short, wrong length) in an I-frame | dropped and logged, no reply, connection stays open | standard text and SCADA behaviour |
| V-14 | CP56Time2a century | two-digit year interpreted as 2000-2099 | -101 clause 7.2.6.18 |
| V-15 | Type IDs for GI and cyclic responses | always the type without time tag (1, 3, 9, 11, 13); time-tagged types only for spontaneous data. Interop (c104 2.2.1, 2026-12-04): c104 matches points by type, so a point with `timestamp: true` must be configured there as the TB/TD/TE/TF type to receive spontaneous and COT 11 messages | 104 clause 9 interoperability list, SCADA configuration |
| V-16 | Command with test bit T=1 | never executed; negative ACT_CON with T mirrored | 104 Ed.2 test procedure, SCADA behaviour |
| V-17 | Known IOA addressed with another command type (e.g. C_DC to a C_SC point); select on a direct-execute point; DCS/RCS 0 or 3 | COT 47 negative for the type mismatch; negative ACT_CON for the others | -101 clause 7.2.6.x and 7.4.x |

## Interop test log

| Date | Peer | Home Assistant | Result |
|---|---|---|---|
| 2026-12-04 | c104 2.2.1 (lib60870, dev-only, in a throwaway container) as client against `dev/docker-compose.yml` | 2026.12.0 | STARTDT, GI, clock sync, C_SC direct and select-before-operate, C_SE_NC, unknown IOA (negative), COT 11 return information: OK. c104 cannot parse the C_TS_TA_1 ACT_CON (client-side limitation). |

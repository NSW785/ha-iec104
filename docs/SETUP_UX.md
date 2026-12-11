# Concept: user-friendly data point setup + quality scale

Status: **Accepted** (2026-12-11): approach B, IOA ranges 1 / 10001 / 20001 / 30001, measured values default to floating point (NC). Implemented in v0.2.0 (U1-U4).

## 1. Problems today (v0.1.2)

| # | Problem | Effect |
|---|---|---|
| P1 | Adding a point starts with a raw IEC type ID (`M_SP_NA_1`, …) | users must know IEC 104 type IDs before anything else |
| P2 | One point per pass through the menu | a switch needs two passes (status + command) plus a manual `feedback_ioa` |
| P3 | IOA typed by hand | collisions, no overview of free addresses |
| P4 | Up to 15 fields on one form, all visible | protocol details mixed with essentials |
| P5 | Services, `value_key`, `service_data` as free text / JSON | typos only fail when the SCADA sends a command |
| P6 | Every change reloads the entry | the SCADA connection drops on each saved point |
| P7 | Edit/delete pick from a dropdown of "IOA · type · entity" | unusable with hundreds of points |
| P8 | Renamed or deleted entities are not noticed | points silently go invalid (IV) |
| P9 | Import/export only via a path in `/config` | needs file access (Samba, VS Code add-on) |

## 2. Approaches considered

**A – Config subentries, one per data point.** This is the HA-native list on
the integration page, with "Add" / "Reconfigure" / "Delete" per subentry.
- Pro: looks familiar.
- Con: lists of 1000+ points end up in `core.config_entries`, the
  integration page becomes an endless list, and every subentry change
  reloads the entry (P6 stays). It also contradicts ADR-004.

**B – Entity-centric wizard with automatic mapping (recommended).** The
options flow is rebuilt around *entities* instead of IEC points. Points stay
in the `DatapointStore` and are applied **without a reload**.
- Pro: solves P1–P9, scales to thousands of points, and the SCADA stays
  connected.
- Con: more flow code, which needs tests.

The rest of this document describes B.

## 3. Wizard (approach B)

### 3.1 Main menu

```
IEC 104 server :2404 (CA 1)
128 data points · 96 monitoring · 32 commands · IOA 1–4012 in use
2 problems: sensor.old_meter missing, light.hall renamed  → see Repairs

  ➕ Add entities
  ✏️ Edit entity
  🗑️ Remove entities
  📋 Show data point list
  📥 Import (upload or file)      📤 Export
  ⚙️ Connection settings          🔢 Address and default settings
```

### 3.2 "Add entities"

1. **Select entities:** an entity selector with `multiple: true`, filtered to
   supported domains and excluding entities that are already mapped. The
   selector has built-in search. Devices and areas can be added too, which
   adds all of their entities.
2. **Automatic proposal:** each entity gets points from its domain and
   device class (table 3.4). IOAs are the next free addresses in the range
   of their category (3.5). Status and command are linked automatically
   (`feedback_ioa`).
3. **Preview** (markdown table in the step description):

   | Entity | Point | Type | IOA |
   |---|---|---|---|
   | Hall light | State | Single point | 1 |
   |  | Switch | Single command | 20001 |
   | Garage gate | Position | Double point | 2 |
   |  | Open/close | Double command | 20002 |
   | Transformer power | Measured value | Floating point | 10001 |
   | ~~sensor.text~~ | – | not numeric, skipped | – |

   Choices: **Apply** · **Adjust individually** (one page per entity, see
   3.3) · **Cancel**.

### 3.3 Form per entity (create and edit)

An entity with several points gets one page per point ("Point 1 of 2").
Each page shows **only the essentials** at the top. Everything else sits in
collapsed **sections** (`data_entry_flow.section`, available since HA 2024.8).

```
Hall light – Switch (single command C_SC_NA_1)
  IOA                [20001]
  ▸ Execution        select-before-operate, activation termination,
                     return information to [State (IOA 1)]
  ▸ Services         ON: [light.turn_on ▾]   OFF: [light.turn_off ▾]
                     additional data (YAML)
```

- **Type** is a dropdown with readable names, for example "Measured value,
  floating point (M_ME_NC_1)". Only the types that fit the domain are
  offered.
- **Services** are a dropdown of the services available for the domain
  (from `hass.services`), with a custom value allowed. They are checked when
  saving, not only when the first command arrives (P5).
- **Measured values:** *transmission* (deadband absolute/percent, cyclic
  interval, time tag) and *scaling* (scale, offset, range) as collapsed
  sections.
- **Edit** selects the entity with an entity selector limited to mapped
  entities (searchable), which solves P7, and then shows the same pages.
  **Remove** uses an entity selector with multiple selection.

### 3.4 Automatic mapping

| Domain / condition | Monitoring | Command / setpoint |
|---|---|---|
| `binary_sensor`, `device_tracker`, `person` | single point | – |
| `switch`, `light`, `fan`, `input_boolean`, `siren`, `automation` | single point | single command (turn_on/off) |
| `cover`, `valve` | double point | double command (open/close) |
| `button`, `input_button`, `scene`, `script` | – | single command (press/turn_on) |
| `sensor` with a numeric state | measured value (default format, 3.5) | – |
| `number`, `input_number` | measured value | setpoint (set_value) |
| `climate`, `water_heater` | measured value of `current_temperature` and of `temperature` | setpoint (set_temperature) |
| `light` with brightness (optional checkbox) | + measured value of brightness | + setpoint (`brightness_pct`) |
| anything else (non-numeric `sensor`, `lock`, …) | listed in the preview as "not supported" | – |

`lock` (locked/unlocked/jammed → double point) is not in the converters yet.
It is a candidate for a later extension.

### 3.5 Address and default settings (new menu entry)

| Setting | Default | Meaning |
|---|---|---|
| Start IOA, monitoring (single/double points) | 1 | next free IOA from here |
| Start IOA, measured values | 10001 | |
| Start IOA, commands | 20001 | |
| Start IOA, setpoints | 30001 | |
| Format of measured values | floating point (NC) | alternative: scaled (NB), normalized (NA) |
| Time tag for spontaneous events | on | can be overridden per point |

If a range is full, the next free IOA after it is used and the preview
points this out.

### 3.6 Changes without a reload (P6)

`ControlledStation` gets `set_points(points, commands)`. The hub updates the
process image and the state subscriptions at runtime.
- **The connection stays open.** New points are included from the next GI
  and changes to them are sent spontaneously.
- Removed points are no longer sent. A select-before-operate selection that
  is still pending on them is discarded.
- Only *connection settings* (port, timers, whitelist) still need a reload.
  The form says so.

### 3.7 Entity renames and deletions (P8)

- **Rename:** the hub listens to `entity_registry_updated` and updates
  `entity_id` in the store automatically. The IOA stays.
- **Deletion, or an entity missing at startup:** a repair issue ("Data point
  IOA 1 refers to sensor.old_meter, which no longer exists"). Its fix flow
  offers "pick a different entity" or "remove the data point". Until then
  the point is sent with IV, as today.

### 3.8 Import and export (P9)

- **Import:** file upload (`FileSelector`, `.yaml/.yml/.csv`) *or*, as
  before, a path under `/config`. Before applying, a **preview** shows "120
  new, 8 changed, 3 removed (with replace)". As today, nothing is applied if
  there are errors, and the first 10 errors are listed.
- **Export:** as before, to a file under `/config`. A flow cannot offer a
  download, so the completion message names the path.

## 4. Quality scale (Nabu Casa / Home Assistant Integration Quality Scale)

The quality scale is written for core integrations. For a HACS integration
we track it voluntarily in `custom_components/iec104/quality_scale.yaml`
(statuses done/todo/exempt), without the `quality_scale` key in the manifest.
Whether hassfest accepts the file in a custom integration will be checked in
CI. **Target: Gold**, plus Platinum's `strict-typing` and `async-dependency`.

| Tier | Rule | Status today | Action |
|---|---|---|---|
| Bronze | config-flow (with `data_description`) | partly: options and point forms lack descriptions | descriptions for every field |
| Bronze | test-before-configure | missing | config flow checks that the port can be bound (`port_in_use`) |
| Bronze | docs-removal-instructions | missing | README section "Removal" |
| Bronze | docs-actions / -conditions / -triggers | actions documented; no conditions/triggers | the latter two exempt |
| Bronze | brands | local `brand/` folder | done (HACS) |
| Bronze | other rules (unique-config-entry, runtime-data, has-entity-name, entity-unique-id, entity-event-setup, action-setup, common-modules, dependency-transparency, config-flow-test-coverage, test-before-setup, appropriate-polling) | done | appropriate-polling exempt (push) |
| Silver | test-coverage > 95 % **per module** | `connection.py` 92 %, `transport.py` 95 %, `__init__.py` 95 % | add tests |
| Silver | action-exceptions | done | translated in Gold |
| Silver | docs-configuration-parameters / docs-installation-parameters | partly | document every option field |
| Silver | log-when-unavailable | missing for "port lost" or "no SCADA for a long time" | log once when lost and once when back |
| Silver | reauthentication-flow | – | exempt (no credentials) |
| Silver | config-entry-unloading, integration-owner, parallel-updates, entity-unavailable | done | entity-unavailable exempt (local server) |
| Gold | reconfiguration-flow | missing | change port, CA and bind address without deleting the entry |
| Gold | repair-issues | missing | 3.7, plus "port in use" |
| Gold | exception-translations | missing | translate `ServiceValidationError` / `HomeAssistantError` |
| Gold | icon-translations | missing (`icons.json`) | icons for diagnostic entities, menu entries and services |
| Gold | entity-disabled-by-default | missing | I-frame counters and clock deviation disabled by default |
| Gold | docs-troubleshooting, docs-use-cases, docs-examples, docs-supported-functions, docs-data-update, docs-known-limitations | partly | complete README (DE/EN) |
| Gold | devices, diagnostics, entity-category, entity-device-class, entity-translations | done | – |
| Gold | discovery, discovery-update-info, docs-supported-devices, dynamic-devices, stale-devices | – | exempt (a server without discoverable devices; one device per entry) |
| Platinum | strict-typing, async-dependency | done | – |
| Platinum | inject-websession | – | exempt (no HTTP) |

## 5. Implementation (proposed milestones, each with its own PR)

| # | Branch | Content |
|---|---|---|
| U1 | `feat/hot-reload-points` | `set_points` in the station and hub, changes without reload, follow entity renames, repair issue for missing entities |
| U2 | `feat/setup-wizard` | new options flow: add (auto-mapping, preview), edit/remove by entity, sections, service dropdowns, address and default settings, readable type names; migration of existing points without changes |
| U3 | `feat/import-preview` | file upload, import preview, data point list as an overview step |
| U4 | `chore/quality-scale` | `quality_scale.yaml`, test-before-configure, reconfigure flow, exception and icon translations, disabled-by-default, coverage > 95 % per module, logging, README completed, **v0.2.0** |

Existing data points stay unchanged: the store format is only extended
(minor version), and YAML/CSV keeps its field names.

## 6. Open questions

1. Approach B (wizard, recommended) or A (subentries)?
2. Default IOA ranges (3.5): 1 / 10001 / 20001 / 30001 as proposed, or does
   your SCADA project have its own scheme?
3. Should measured values default to floating point (NC)? Many SCADA systems
   prefer scaled values (NB) with a factor.

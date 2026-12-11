"""Options flow: entity wizard, data point pages and connection settings.

See docs/SETUP_UX.md, section 3. Data points live in the DatapointStore,
not in the options; changing them is applied without a reload. Only the
connection settings reload the entry.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_HOST
from homeassistant.core import split_entity_id
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.helpers.translation import async_get_translations

from .const import (
    ATTR_PATH,
    ATTR_REPLACE,
    CONF_ALLOWED_CLIENTS,
    CONF_CLOCK_OFFSET,
    CONF_END_OF_INIT,
    CONF_LOCAL_TIME,
    CONF_MAX_CONNECTIONS,
    CONF_REJECT_QUALIFIER,
    CONF_SELECT_TIMEOUT,
    DOMAIN,
)
from .datapoints import (
    COMMAND_TYPES,
    MONITOR_TYPES,
    Datapoint,
    datapoint_to_dict,
    parse_datapoint,
    validate_datapoints,
)
from .iec104proto.asdu import MAX_IOA
from .iec104proto.server import parse_networks
from .iec104proto.session import ApciParameters
from .issues import async_missing_entities
from .mapping_io import (
    ImportPlan,
    MappingError,
    async_export,
    async_import,
    async_import_upload,
    plan_import,
)
from .store import DatapointStore, async_save_and_apply
from .wizard import (
    CATEGORY_TYPES,
    CONF_DEFAULT_TIMESTAMP,
    CONF_MEASURED_FORMAT,
    CONF_START_COMMAND,
    CONF_START_MEASURED,
    CONF_START_SETPOINT,
    CONF_START_STATUS,
    MEASURED_FORMATS,
    NO_VALUE,
    SUPPORTED_DOMAINS,
    AddressSettings,
    Category,
    EntityInfo,
    IoaAllocator,
    Proposal,
    category,
    datapoint_rows,
    md_escape,
    propose,
    remove_points,
)

# Form keys of the wizard steps.
CONF_ENTITIES = "entities"
CONF_DEVICES = "devices"
CONF_AREAS = "areas"
CONF_BRIGHTNESS = "brightness"
CONF_ENTITY = "entity"
CONF_POINT = "point"
CONF_POINTS = "points"
CONF_TYPE = "type_id"
CONF_FILE = "file"

# Sections of the data point page (docs/SETUP_UX.md, 3.3).
SECTION_EXECUTION = "execution"
SECTION_SERVICES = "services"
SECTION_TRANSMISSION = "transmission"
SECTION_SCALING = "scaling"
SECTION_ADVANCED = "advanced"
SECTIONS = (
    SECTION_EXECUTION,
    SECTION_SERVICES,
    SECTION_TRANSMISSION,
    SECTION_SCALING,
    SECTION_ADVANCED,
)


class Iec104OptionsFlow(OptionsFlowWithReload):
    """Menu with the entity wizard, data point pages and settings."""

    def __init__(self) -> None:
        """Initialize the flow state."""
        self._points: list[Datapoint] = []
        # Pages of the point editor: points still to show, points done and
        # the IOAs of the stored points they replace.
        self._queue: list[Datapoint] = []
        self._done: list[Datapoint] = []
        self._kept: list[Datapoint] = []  # stored points not being edited
        self._total = 0
        self._proposals: list[Proposal] = []
        self._overflow: set[int] = set()
        self._plan: ImportPlan | None = None

    @property
    def _settings(self) -> AddressSettings:
        return AddressSettings.from_options(self.config_entry.options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the main menu with an overview of the data points."""
        self._points = await DatapointStore(
            self.hass, self.config_entry.entry_id
        ).async_load()
        commands = sum(dp.is_command for dp in self._points)
        ioas = [dp.ioa for dp in self._points]
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "add_entities",
                "edit_entity",
                "remove_entities",
                "list_points",
                "add_point",
                "import_points",
                "export_points",
                "addresses",
                "settings",
            ],
            description_placeholders={
                "count": str(len(self._points)),
                "monitoring": str(len(self._points) - commands),
                "commands": str(commands),
                "range": f"{min(ioas)}{NO_VALUE}{max(ioas)}" if ioas else NO_VALUE,
            },
        )

    # ------------------------------------------------------- add entities

    async def async_step_add_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select entities, devices or areas to map automatically."""
        errors: dict[str, str] = {}
        if user_input is not None:
            entity_ids = self._expand(
                user_input.get(CONF_ENTITIES, []),
                user_input.get(CONF_DEVICES, []),
                user_input.get(CONF_AREAS, []),
            )
            if not entity_ids:
                errors["base"] = "no_entities"
            else:
                self._proposals, self._overflow = propose(
                    (self._entity_info(entity_id) for entity_id in entity_ids),
                    self._settings,
                    self._points,
                    brightness=bool(user_input.get(CONF_BRIGHTNESS)),
                )
                if any(p.points for p in self._proposals):
                    return await self.async_step_add_preview()
                errors["base"] = "nothing_to_add"
        mapped = sorted({dp.entity_id for dp in self._points})
        schema = vol.Schema(
            {
                vol.Optional(CONF_ENTITIES): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        multiple=True,
                        domain=SUPPORTED_DOMAINS,
                        exclude_entities=mapped,
                    )
                ),
                vol.Optional(CONF_DEVICES): selector.DeviceSelector(
                    selector.DeviceSelectorConfig(multiple=True)
                ),
                vol.Optional(CONF_AREAS): selector.AreaSelector(
                    selector.AreaSelectorConfig(multiple=True)
                ),
                vol.Optional(CONF_BRIGHTNESS, default=False): _BOOL,
            }
        )
        return self.async_show_form(
            step_id="add_entities",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_add_preview(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the proposed points with their IOAs."""
        types = await self._translated("type_id")
        skips = await self._translated("skip_reason")
        rows = datapoint_rows(self._proposals, types, skips, self._overflow)
        return self.async_show_menu(
            step_id="add_preview",
            menu_options=["add_apply", "add_adjust", "add_entities"],
            description_placeholders={
                "count": str(sum(len(p.points) for p in self._proposals)),
                "table": "\n".join(rows),
            },
        )

    async def async_step_add_apply(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Store the proposed points as they are."""
        new = [dp for p in self._proposals for dp in p.points]
        return await self._finish([*self._points, *new])

    async def async_step_add_adjust(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show one page per proposed point."""
        self._start_pages([dp for p in self._proposals for dp in p.points])
        return await self.async_step_point()

    async def async_step_add_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add one point of any type to any entity (expert path)."""
        if user_input is not None:
            type_id = user_input[CONF_TYPE].upper()
            alloc = IoaAllocator(self._settings, (dp.ioa for dp in self._points))
            point = Datapoint(
                alloc.next(category(type_id)),
                type_id,
                user_input[CONF_ENTITY],
                timestamp=not type_id.startswith("C_") and self._settings.timestamp,
            )
            self._start_pages([point])
            return await self.async_step_point()
        return self.async_show_form(
            step_id="add_point",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ENTITY): selector.EntitySelector(),
                    vol.Required(CONF_TYPE): _type_selector(
                        MONITOR_TYPES + COMMAND_TYPES
                    ),
                }
            ),
        )

    # ------------------------------------------------------ edit / remove

    async def async_step_edit_entity(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose an entity (all its points) or a single point to edit."""
        if not self._points:
            return self.async_abort(reason="no_points")
        errors: dict[str, str] = {}
        if user_input is not None:
            entity = user_input.get(CONF_ENTITY)
            ioa = user_input.get(CONF_POINT)
            chosen = [
                dp
                for dp in self._points
                if dp.entity_id == entity or (ioa and dp.ioa == int(ioa))
            ]
            if chosen:
                self._start_pages(chosen, replaces=True)
                return await self.async_step_point()
            errors["base"] = "nothing_selected"
        return self.async_show_form(
            step_id="edit_entity",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_ENTITY): self._mapped_selector(),
                    vol.Optional(CONF_POINT): self._point_selector(),
                }
            ),
            errors=errors,
        )

    async def async_step_remove_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove all points of entities, or single points."""
        if not self._points:
            return self.async_abort(reason="no_points")
        errors: dict[str, str] = {}
        if user_input is not None:
            entities = user_input.get(CONF_ENTITIES) or []
            ioas = [int(ioa) for ioa in user_input.get(CONF_POINTS) or []]
            if entities or ioas:
                return await self._finish(
                    remove_points(self._points, entities=entities, ioas=ioas)
                )
            errors["base"] = "nothing_selected"
        return self.async_show_form(
            step_id="remove_entities",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_ENTITIES): self._mapped_selector(multiple=True),
                    vol.Optional(CONF_POINTS): self._point_selector(multiple=True),
                }
            ),
            errors=errors,
        )

    # ---------------------------------------------------- data point page

    def _start_pages(
        self, points: Iterable[Datapoint], *, replaces: bool = False
    ) -> None:
        # Monitoring points first: their IOA changes are carried over to the
        # commands that report back on them.
        self._queue = sorted(points, key=lambda dp: (dp.is_command, dp.ioa))
        self._done = []
        edited = {dp.ioa for dp in self._queue} if replaces else set()
        self._kept = [dp for dp in self._points if dp.ioa not in edited]
        self._total = len(self._queue)

    async def async_step_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit one data point; the essentials on top, the rest in sections."""
        current = self._queue[0]
        errors: dict[str, str] = {}
        placeholders = {
            "entity": self._entity_name(current.entity_id),
            "entity_id": current.entity_id,
            "number": str(len(self._done) + 1),
            "total": str(self._total),
            "error": "",
        }
        if user_input is not None:
            point = self._parse_page(current, user_input, errors, placeholders)
            if point is not None and len(self._queue) > 1:
                self._accept(current, point)
                return await self.async_step_point()
            if point is not None:  # last page: store everything at once
                final = [
                    *self._relink(self._kept, current, point),
                    *self._relink(self._done, current, point),
                    point,
                ]
                result = await self._finish_page(final, errors, placeholders)
                if result is not None:
                    return result
        return self._show_page(current, user_input, errors, placeholders)

    def _show_page(
        self,
        current: Datapoint,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
        placeholders: dict[str, str],
    ) -> ConfigFlowResult:
        schema = _page_schema(
            current,
            self._feedback_options(current),
            self._service_options(current.entity_id),
        )
        values = user_input or _page_values(current)
        return self.async_show_form(
            step_id="point",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
            description_placeholders=placeholders,
            last_step=len(self._queue) == 1,
        )

    def _parse_page(
        self,
        current: Datapoint,
        user_input: dict[str, Any],
        errors: dict[str, str],
        placeholders: dict[str, str],
    ) -> Datapoint | None:
        # Fields the page does not show for this category are kept.
        shown = {key for keys in _layout(current).values() for key in keys}
        row: dict[str, Any] = {
            key: value
            for key, value in datapoint_to_dict(current).items()
            if key not in shown
        }
        row["entity_id"] = current.entity_id
        for key, value in user_input.items():
            if key in SECTIONS:
                row |= value
            else:
                row[key] = value
        row = {k: v for k, v in row.items() if v not in (None, "", {})}
        row[CONF_TYPE] = str(row[CONF_TYPE]).upper()
        if "feedback_ioa" in row:
            row["feedback_ioa"] = int(row["feedback_ioa"])
        try:
            point = parse_datapoint(row)
        except (vol.Invalid, ValueError) as err:
            errors["base"] = "invalid_point"
            placeholders["error"] = str(err)
            return None
        if point.ioa in self._used_ioas(current):
            errors["base"] = "duplicate_ioa"
            return None
        domain = split_entity_id(point.entity_id)[0]
        for name in (point.service_on, point.service_off, point.service):
            if not name:
                continue
            service_domain, _, service = name.rpartition(".")
            if not self.hass.services.has_service(service_domain or domain, service):
                errors["base"] = "unknown_service"
                placeholders["error"] = name
                return None
        return point

    def _used_ioas(self, current: Datapoint) -> set[int]:
        pending = {dp.ioa for dp in self._queue if dp is not current}
        return {dp.ioa for dp in [*self._kept, *self._done]} | pending

    def _accept(self, current: Datapoint, point: Datapoint) -> None:
        """Move a page to done and follow its IOA in the remaining pages."""
        self._queue.pop(0)
        self._queue = self._relink(self._queue, current, point)
        self._kept = self._relink(self._kept, current, point)
        self._done = [*self._relink(self._done, current, point), point]

    @staticmethod
    def _relink(
        points: list[Datapoint], before: Datapoint, after: Datapoint
    ) -> list[Datapoint]:
        if before.is_command or before.ioa == after.ioa:
            return points
        return [
            replace(dp, feedback_ioa=after.ioa) if dp.feedback_ioa == before.ioa else dp
            for dp in points
        ]

    def _feedback_options(self, current: Datapoint) -> list[selector.SelectOptionDict]:
        if not current.is_command:
            return []
        candidates = [*self._kept, *self._done, *self._queue]
        return [
            selector.SelectOptionDict(
                value=str(dp.ioa), label=f"{dp.ioa} · {dp.type_id} · {dp.entity_id}"
            )
            for dp in sorted(candidates, key=lambda dp: dp.ioa)
            if not dp.is_command
        ]

    def _service_options(self, entity_id: str) -> list[str]:
        domain = split_entity_id(entity_id)[0]
        return sorted(self.hass.services.async_services_for_domain(domain))

    # ----------------------------------------------------------- settings

    async def async_step_addresses(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start addresses and defaults for new points (no reload)."""
        if user_input is not None:
            values = {
                key: int(value) if key.startswith("ioa_start_") else value
                for key, value in user_input.items()
            }
            values[CONF_MEASURED_FORMAT] = str(values[CONF_MEASURED_FORMAT]).upper()
            self.automatic_reload = False  # only affects new points
            return self.async_create_entry(data={**self.config_entry.options, **values})
        settings = self._settings
        return self.async_show_form(
            step_id="addresses",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_START_STATUS, default=settings.start_status
                    ): _number(1, MAX_IOA),
                    vol.Required(
                        CONF_START_MEASURED, default=settings.start_measured
                    ): _number(1, MAX_IOA),
                    vol.Required(
                        CONF_START_COMMAND, default=settings.start_command
                    ): _number(1, MAX_IOA),
                    vol.Required(
                        CONF_START_SETPOINT, default=settings.start_setpoint
                    ): _number(1, MAX_IOA),
                    vol.Required(
                        CONF_MEASURED_FORMAT, default=settings.measured_format.lower()
                    ): _type_selector(MEASURED_FORMATS),
                    vol.Required(
                        CONF_DEFAULT_TIMESTAMP, default=settings.timestamp
                    ): _BOOL,
                }
            ),
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit connection and protocol settings (reloads the entry)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                key: int(value) if key in _INT_OPTIONS else value
                for key, value in user_input.items()
            }
            try:
                ApciParameters(**{k: data[k] for k in ("k", "w", "t1", "t2", "t3")})
            except ValueError:
                errors["base"] = "invalid_apci"
            clients = str(data.get(CONF_ALLOWED_CLIENTS, ""))
            try:
                parse_networks([c for c in clients.split(",") if c.strip()])
            except ValueError:
                errors[CONF_ALLOWED_CLIENTS] = "invalid_clients"
            if not errors:
                # Keep the other options (address settings).
                others = {
                    key: value
                    for key, value in self.config_entry.options.items()
                    if key not in _SETTINGS_KEYS
                }
                return self.async_create_entry(data=others | data)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                _SETTINGS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    # ------------------------------------------------------ import / export

    async def async_step_import_points(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Upload a YAML or CSV file, or name one in the configuration dir."""
        errors: dict[str, str] = {}
        placeholders = {"errors": ""}
        if user_input is not None:
            upload = user_input.get(CONF_FILE)
            path = str(user_input.get(ATTR_PATH) or "").strip()
            try:
                if bool(upload) == bool(path):
                    errors["base"] = "one_source"
                else:
                    imported = await (
                        async_import_upload(self.hass, upload)
                        if upload
                        else async_import(self.hass, path)
                    )
                    self._plan = plan_import(
                        self._points, imported, replace=user_input[ATTR_REPLACE]
                    )
                    return await self.async_step_import_preview()
            except MappingError as err:
                errors["base"] = "import_failed"
                placeholders["errors"] = "\n".join(err.errors[:10])
        values = {k: v for k, v in (user_input or {}).items() if k != CONF_FILE}
        return self.async_show_form(
            step_id="import_points",
            data_schema=self.add_suggested_values_to_schema(
                _IMPORT_SCHEMA, values or {ATTR_REPLACE: True}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_import_preview(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what the import changes before it is stored."""
        plan = self._plan
        assert plan is not None
        lines = [
            *(_change_line("\u2795", dp) for dp in plan.added),
            *(_change_line("\u270f\ufe0f", dp) for dp in plan.changed),
            *(_change_line("\u2796", dp) for dp in plan.removed),
        ]
        shown = lines[:MAX_ROWS]
        return self.async_show_menu(
            step_id="import_preview",
            menu_options=["import_apply", "import_points"],
            description_placeholders={
                "added": str(len(plan.added)),
                "changed": str(len(plan.changed)),
                "removed": str(len(plan.removed)),
                "total": str(len(plan.points)),
                "details": "\n".join(shown),
                "shown": str(len(shown)),
                "lines": str(len(lines)),
            },
        )

    async def async_step_import_apply(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Store and apply the imported list."""
        assert self._plan is not None
        return await self._store(self._plan.points)

    # ------------------------------------------------------------- list

    async def async_step_list_points(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the data point list as a table."""
        types = await self._translated("type_id")
        missing = set(async_missing_entities(self.hass, self._points))
        rows = []
        for dp in self._points[:MAX_ROWS]:
            details = []
            if dp.attribute:
                details.append(f"@{dp.attribute}")
            if dp.feedback_ioa is not None:
                details.append(f"\u21a9 {dp.feedback_ioa}")
            if dp.entity_id in missing:
                details.append("\u26a0\ufe0f")
            rows.append(
                f"| {dp.ioa} | {md_escape(types.get(dp.type_id.lower(), dp.type_id))}"
                f" | `{dp.entity_id}` | {md_escape(' '.join(details))} |"
            )
        return self.async_show_menu(
            step_id="list_points",
            menu_options=["init"],
            description_placeholders={
                "table": "\n".join(rows),
                "shown": str(len(rows)),
                "count": str(len(self._points)),
            },
        )

    async def async_step_export_points(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Export the points to a YAML or CSV file in the configuration dir."""
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            try:
                file = await async_export(
                    self.hass, user_input[ATTR_PATH], self._points
                )
            except MappingError as err:
                errors["base"] = "export_failed"
                placeholders["error"] = str(err)
            else:
                return self.async_abort(
                    reason="export_done",
                    description_placeholders={
                        "path": str(file),
                        "count": str(len(self._points)),
                    },
                )
        return self.async_show_form(
            step_id="export_points",
            data_schema=self.add_suggested_values_to_schema(
                _EXPORT_SCHEMA, user_input or {ATTR_PATH: "iec104/datapoints.yaml"}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    # ------------------------------------------------------------ helpers

    async def _translated(self, selector_key: str) -> dict[str, str]:
        """Return the translated option labels of one of our selectors."""
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector.{selector_key}.options."
        return {
            key.removeprefix(prefix): text
            for key, text in translations.items()
            if key.startswith(prefix)
        }

    def _expand(
        self, entities: list[str], devices: list[str], areas: list[str]
    ) -> list[str]:
        """Return the chosen entities plus those of devices and areas.

        From devices and areas, only enabled, supported entities without an
        entity category (configuration, diagnostic) are taken.
        """
        registry = er.async_get(self.hass)
        result = list(dict.fromkeys(entities))
        mapped = {dp.entity_id for dp in self._points}

        def add(entry: er.RegistryEntry) -> None:
            if (
                entry.entity_category is None
                and entry.disabled_by is None
                and entry.domain in SUPPORTED_DOMAINS
                and entry.entity_id not in mapped
                and entry.entity_id not in result
            ):
                result.append(entry.entity_id)

        for device_id in devices:
            for entry in er.async_entries_for_device(registry, device_id):
                add(entry)
        if areas:
            wanted = set(areas)
            for entry in list(registry.entities.values()):
                if er.async_get_effective_area_id(self.hass, entry) in wanted:
                    add(entry)
        return result

    def _entity_info(self, entity_id: str) -> EntityInfo:
        state = self.hass.states.get(entity_id)
        return EntityInfo(
            entity_id,
            self._entity_name(entity_id),
            state.state if state else None,
            dict(state.attributes) if state else {},
        )

    def _entity_name(self, entity_id: str) -> str:
        if state := self.hass.states.get(entity_id):
            return state.name
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry is not None and (name := entry.name or entry.original_name):
            if entry.device_id and (
                device := dr.async_get(self.hass).async_get(entry.device_id)
            ):
                return f"{device.name_by_user or device.name} {name}"
            return name
        return entity_id

    def _mapped_selector(self, *, multiple: bool = False) -> selector.EntitySelector:
        return selector.EntitySelector(
            selector.EntitySelectorConfig(
                multiple=multiple,
                include_entities=sorted({dp.entity_id for dp in self._points}),
            )
        )

    def _point_selector(self, *, multiple: bool = False) -> selector.SelectSelector:
        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(
                        value=str(dp.ioa),
                        label=f"{dp.ioa} · {dp.type_id} · {dp.entity_id}",
                    )
                    for dp in self._points
                ],
                multiple=multiple,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )

    async def _finish(self, points: list[Datapoint]) -> ConfigFlowResult:
        """Validate, store and apply the list; abort the flow if invalid."""
        valid, problems = validate_datapoints(datapoint_to_dict(dp) for dp in points)
        if problems:
            return self.async_abort(
                reason="save_failed",
                description_placeholders={"error": "; ".join(problems[:5])},
            )
        return await self._store(valid)

    async def _finish_page(
        self,
        points: list[Datapoint],
        errors: dict[str, str],
        placeholders: dict[str, str],
    ) -> ConfigFlowResult | None:
        """Validate, store and apply the list; None with errors if invalid."""
        valid, problems = validate_datapoints(datapoint_to_dict(dp) for dp in points)
        if problems:
            errors["base"] = "invalid_point"
            placeholders["error"] = "; ".join(problems[:5])
            return None
        return await self._store(valid)

    async def _store(self, points: list[Datapoint]) -> ConfigFlowResult:
        await async_save_and_apply(self.hass, self.config_entry, points)
        return self.async_create_entry(data=dict(self.config_entry.options))


_INT_OPTIONS = frozenset({"k", "w", CONF_MAX_CONNECTIONS})


def _number(minimum: float, maximum: float, unit: str = "") -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _type_selector(types: Iterable[str]) -> selector.SelectSelector:
    """Dropdown of type names; readable labels come from the translations."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            # Translation keys must be lower case.
            options=[t.lower() for t in types],
            translation_key="type_id",
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


_BOOL = selector.BooleanSelector()
_TEXT = selector.TextSelector()
_ANY_NUMBER = selector.NumberSelector(
    selector.NumberSelectorConfig(step="any", mode=selector.NumberSelectorMode.BOX)
)

_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_HOST): _TEXT,
        vol.Required("k", default=12): _number(1, 32767),
        vol.Required("w", default=8): _number(1, 32767),
        vol.Required("t1", default=15): _number(1, 255, unit="s"),
        vol.Required("t2", default=10): _number(1, 255, unit="s"),
        vol.Required("t3", default=20): _number(1, 172800, unit="s"),
        vol.Optional(CONF_ALLOWED_CLIENTS, default=""): _TEXT,
        vol.Required(CONF_MAX_CONNECTIONS, default=2): _number(1, 16),
        vol.Required(CONF_LOCAL_TIME, default=False): _BOOL,
        vol.Required(CONF_END_OF_INIT, default=True): _BOOL,
        vol.Required(CONF_CLOCK_OFFSET, default=False): _BOOL,
        vol.Required(CONF_REJECT_QUALIFIER, default=False): _BOOL,
        vol.Required(CONF_SELECT_TIMEOUT, default=10): _number(1, 600, unit="s"),
    }
)
_SETTINGS_KEYS = frozenset(str(key) for key in _SETTINGS_SCHEMA.schema)
_IMPORT_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_FILE): selector.FileSelector(
            selector.FileSelectorConfig(accept=".yaml,.yml,.csv")
        ),
        vol.Optional(ATTR_PATH): _TEXT,
        vol.Required(ATTR_REPLACE): _BOOL,
    }
)
MAX_ROWS = 200  # rows of the tables shown in the flow


def _change_line(mark: str, dp: Datapoint) -> str:
    return f"- {mark} {dp.ioa} \u00b7 {dp.type_id} \u00b7 `{dp.entity_id}`"


_EXPORT_SCHEMA = vol.Schema({vol.Required(ATTR_PATH): _TEXT})


def _page_values(dp: Datapoint) -> dict[str, Any]:
    """Return the values of a point, grouped like the page schema."""
    flat = datapoint_to_dict(dp) | {
        "timestamp": dp.timestamp,
        "invert": dp.invert,
        "select_before_operate": dp.select_before_operate,
        "act_term": dp.act_term,
    }
    flat[CONF_TYPE] = dp.type_id.lower()
    if dp.feedback_ioa is not None:
        flat["feedback_ioa"] = str(dp.feedback_ioa)
    values: dict[str, Any] = {}
    layout = _layout(dp)
    for key, value in flat.items():
        target = next(
            (name for name, keys in layout.items() if name and key in keys), None
        )
        if target is None:
            values[key] = value
        else:
            values.setdefault(target, {})[key] = value
    for name in layout:
        if name:
            values.setdefault(name, {})
    return values


def _layout(dp: Datapoint) -> dict[str, tuple[str, ...]]:
    """Fields per section ("" = top of the page) for the point's category."""
    cat = category(dp.type_id)
    if cat is Category.STATUS:
        return {
            "": ("ioa", CONF_TYPE, "timestamp", "invert"),
            SECTION_ADVANCED: ("attribute", "entity_id"),
        }
    if cat is Category.MEASURED:
        return {
            "": ("ioa", CONF_TYPE, "timestamp"),
            SECTION_TRANSMISSION: ("deadband_abs", "deadband_pct", "cyclic_s"),
            SECTION_SCALING: ("scale", "offset", "range_min", "range_max"),
            SECTION_ADVANCED: ("attribute", "entity_id"),
        }
    if cat is Category.COMMAND:
        return {
            "": ("ioa", CONF_TYPE, "feedback_ioa"),
            SECTION_EXECUTION: ("select_before_operate", "act_term", "invert"),
            SECTION_SERVICES: ("service_on", "service_off", "service_data"),
            SECTION_ADVANCED: ("entity_id",),
        }
    return {
        "": ("ioa", CONF_TYPE, "feedback_ioa"),
        SECTION_EXECUTION: ("select_before_operate", "act_term"),
        SECTION_SCALING: ("scale", "offset"),
        SECTION_SERVICES: ("service", "value_key", "service_data"),
        SECTION_ADVANCED: ("entity_id",),
    }


def _page_schema(
    dp: Datapoint,
    feedback: list[selector.SelectOptionDict],
    services: list[str],
) -> vol.Schema:
    """Form of one point: only the fields of its category."""
    service = selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=services,
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )
    types = CATEGORY_TYPES[category(dp.type_id)]
    selectors: dict[str, Any] = {
        "ioa": _number(1, MAX_IOA),
        CONF_TYPE: _type_selector(types),
        "feedback_ioa": selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=feedback, mode=selector.SelectSelectorMode.DROPDOWN
            )
        ),
        "entity_id": selector.EntitySelector(),
        "attribute": _TEXT,
        "value_key": _TEXT,
        "service_on": service,
        "service_off": service,
        "service": service,
        "service_data": selector.ObjectSelector(),
    }
    required = {"ioa", CONF_TYPE, "entity_id"}
    booleans = {"timestamp", "invert", "select_before_operate", "act_term"}

    def fields(keys: tuple[str, ...]) -> dict[Any, Any]:
        out: dict[Any, Any] = {}
        for key in keys:
            if key in booleans:
                out[vol.Optional(key, default=False)] = _BOOL
            elif key in required:
                out[vol.Required(key)] = selectors[key]
            else:
                out[vol.Optional(key)] = selectors.get(key, _ANY_NUMBER)
        return out

    schema: dict[Any, Any] = {}
    for name, keys in _layout(dp).items():
        if not name:
            schema |= fields(keys)
        else:
            schema[vol.Required(name)] = section(
                vol.Schema(fields(keys)), {"collapsed": True}
            )
    return vol.Schema(schema)

"""Config flow for the IEC 60870-5-104 integration."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    ATTR_PATH,
    ATTR_REPLACE,
    CONF_ALLOWED_CLIENTS,
    CONF_CLOCK_OFFSET,
    CONF_COMMON_ADDRESS,
    CONF_END_OF_INIT,
    CONF_LOCAL_TIME,
    CONF_MAX_CONNECTIONS,
    CONF_REJECT_QUALIFIER,
    CONF_SELECT_TIMEOUT,
    DEFAULT_COMMON_ADDRESS,
    DEFAULT_PORT,
    DOMAIN,
    MAX_COMMON_ADDRESS,
    MAX_PORT,
    MIN_COMMON_ADDRESS,
    MIN_PORT,
)
from .datapoints import (
    COMMAND_TYPES,
    DEFAULTS,
    MONITOR_TYPES,
    Datapoint,
    datapoint_to_dict,
    parse_datapoint,
    validate_datapoints,
)
from .iec104proto.asdu import MAX_IOA
from .iec104proto.server import parse_networks
from .iec104proto.session import ApciParameters
from .iec104proto.types import MEASURED_TYPES, SETPOINT_TYPES, TypeID
from .mapping_io import MappingError, async_export
from .services import async_import_points
from .store import DatapointStore


def _user_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Build the schema for the user step."""
    return vol.Schema(
        {
            vol.Required(
                CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=MIN_PORT,
                    max=MAX_PORT,
                    step=1,
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_COMMON_ADDRESS,
                default=defaults.get(CONF_COMMON_ADDRESS, DEFAULT_COMMON_ADDRESS),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=MIN_COMMON_ADDRESS,
                    max=MAX_COMMON_ADDRESS,
                    step=1,
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


class Iec104ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for IEC 60870-5-104."""

    VERSION = 1
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> Iec104OptionsFlow:
        """Return the options flow."""
        return Iec104OptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            port = int(user_input[CONF_PORT])
            common_address = int(user_input[CONF_COMMON_ADDRESS])
            if not MIN_PORT <= port <= MAX_PORT:
                errors[CONF_PORT] = "invalid_port"
            if not MIN_COMMON_ADDRESS <= common_address <= MAX_COMMON_ADDRESS:
                errors[CONF_COMMON_ADDRESS] = "invalid_common_address"
            if not errors:
                # Only one server may listen on a given TCP port.
                await self.async_set_unique_id(f"port_{port}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"IEC 104 server :{port} (CA {common_address})",
                    data={CONF_PORT: port, CONF_COMMON_ADDRESS: common_address},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input or {}),
            errors=errors,
        )


class Iec104OptionsFlow(OptionsFlowWithReload):
    """Connection settings and data point management (menu based).

    Data points live in the DatapointStore, not in the options; changing
    them schedules a reload of the entry.
    """

    def __init__(self) -> None:
        """Initialize the flow state."""
        self._points: list[Datapoint] = []
        self._type_id = ""
        self._editing: Datapoint | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        self._points = await DatapointStore(
            self.hass, self.config_entry.entry_id
        ).async_load()
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "settings",
                "add_point",
                "edit_point",
                "delete_point",
                "import_points",
                "export_points",
            ],
        )

    # ------------------------------------------------------------ settings

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit connection and protocol settings."""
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
                return self.async_create_entry(data=data)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                _SETTINGS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    # -------------------------------------------------------------- points

    async def async_step_add_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the type of a new point."""
        if user_input is not None:
            self._type_id = user_input["type_id"].upper()
            self._editing = None
            return await self.async_step_point()
        return self.async_show_form(
            step_id="add_point",
            data_schema=vol.Schema(
                {
                    vol.Required("type_id"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            # Translation keys must be lower case.
                            options=[t.lower() for t in MONITOR_TYPES + COMMAND_TYPES],
                            translation_key="type_id",
                        )
                    )
                }
            ),
        )

    async def async_step_edit_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the point to edit."""
        if not self._points:
            return self.async_abort(reason="no_points")
        if user_input is not None:
            ioa = int(user_input["ioa"])
            self._editing = next(dp for dp in self._points if dp.ioa == ioa)
            self._type_id = self._editing.type_id
            return await self.async_step_point()
        return self.async_show_form(
            step_id="edit_point",
            data_schema=vol.Schema({vol.Required("ioa"): self._point_selector()}),
        )

    async def async_step_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the fields of a new or existing point."""
        errors: dict[str, str] = {}
        placeholders = {"type_id": self._type_id, "error": ""}
        if user_input is not None:
            row = {k: v for k, v in user_input.items() if v not in (None, "", {})} | {
                "type_id": self._type_id
            }
            others = [dp for dp in self._points if dp is not self._editing]
            try:
                point = parse_datapoint(row)
            except (vol.Invalid, ValueError) as err:
                errors["base"] = "invalid_point"
                placeholders["error"] = str(err)
            else:
                if any(dp.ioa == point.ioa for dp in others):
                    errors["ioa"] = "duplicate_ioa"
                else:
                    result = await self._save([*others, point], placeholders)
                    if result is not None:
                        return result
                    errors["base"] = "invalid_point"
        defaults = (datapoint_to_dict(self._editing) if self._editing else {}) | (
            user_input or {}
        )
        return self.async_show_form(
            step_id="point",
            data_schema=_point_schema(self._type_id, defaults),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_delete_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Delete points."""
        if not self._points:
            return self.async_abort(reason="no_points")
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            remove = {int(ioa) for ioa in user_input["ioa"]}
            keep = [dp for dp in self._points if dp.ioa not in remove]
            result = await self._save(keep, placeholders)
            if result is not None:
                return result
            errors["base"] = "invalid_point"
        return self.async_show_form(
            step_id="delete_point",
            data_schema=vol.Schema(
                {vol.Required("ioa"): self._point_selector(multiple=True)}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    # ------------------------------------------------------ import / export

    async def async_step_import_points(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Import a YAML or CSV file from the configuration directory."""
        errors: dict[str, str] = {}
        placeholders = {"errors": ""}
        if user_input is not None:
            try:
                await async_import_points(
                    self.hass,
                    self.config_entry,
                    user_input[ATTR_PATH],
                    user_input[ATTR_REPLACE],
                )
            except MappingError as err:
                errors["base"] = "import_failed"
                placeholders["errors"] = "\n".join(err.errors[:10])
            else:
                return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="import_points",
            data_schema=self.add_suggested_values_to_schema(
                _IMPORT_SCHEMA, user_input or {ATTR_REPLACE: True}
            ),
            errors=errors,
            description_placeholders=placeholders,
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

    async def _save(
        self, points: list[Datapoint], placeholders: dict[str, str]
    ) -> ConfigFlowResult | None:
        """Validate the whole list, store it and finish; None on errors."""
        valid, errors = validate_datapoints(datapoint_to_dict(dp) for dp in points)
        if errors:
            placeholders["error"] = "; ".join(errors[:5])
            return None
        await DatapointStore(self.hass, self.config_entry.entry_id).async_save(valid)
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        return self.async_create_entry(data=dict(self.config_entry.options))


_INT_OPTIONS = frozenset({"k", "w", CONF_MAX_CONNECTIONS})


def _number(minimum: float, maximum: float, unit: str = "") -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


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
_IMPORT_SCHEMA = vol.Schema(
    {vol.Required(ATTR_PATH): _TEXT, vol.Required(ATTR_REPLACE): _BOOL}
)
_EXPORT_SCHEMA = vol.Schema({vol.Required(ATTR_PATH): _TEXT})


def _point_schema(type_id: str, values: dict[str, Any]) -> vol.Schema:
    """Form for one point; only the fields that apply to its type."""
    command = type_id in COMMAND_TYPES
    setpoint = TypeID[type_id] in SETPOINT_TYPES if command else False
    measured = TypeID[type_id] in MEASURED_TYPES if not command else False
    fields: dict[str, Any] = {
        "ioa": (True, _number(1, MAX_IOA)),
        "entity_id": (True, selector.EntitySelector()),
    }
    if command:
        fields |= {
            "select_before_operate": _BOOL,
            "act_term": _BOOL,
            "feedback_ioa": _number(1, MAX_IOA),
        }
        if setpoint:
            fields |= {"service": _TEXT, "value_key": _TEXT}
        else:
            fields |= {"service_on": _TEXT, "service_off": _TEXT, "invert": _BOOL}
        fields["service_data"] = selector.ObjectSelector()
    else:
        fields |= {"attribute": _TEXT, "timestamp": _BOOL, "invert": _BOOL}
        if measured:
            fields |= dict.fromkeys(
                ("deadband_abs", "deadband_pct", "range_min", "range_max", "cyclic_s"),
                _ANY_NUMBER,
            )
    if measured or setpoint:
        fields |= {"scale": _ANY_NUMBER, "offset": _ANY_NUMBER}
    schema: dict[Any, Any] = {}
    for key, spec in fields.items():
        required, sel = spec if isinstance(spec, tuple) else (False, spec)
        value = values.get(key, DEFAULTS.get(key))
        if sel is _BOOL:
            schema[vol.Optional(key, default=bool(value))] = sel
        else:
            marker = vol.Required if required else vol.Optional
            schema[marker(key, description={"suggested_value": value})] = sel
    return vol.Schema(schema)

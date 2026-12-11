"""Config flow for the IEC 60870-5-104 integration."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_COMMON_ADDRESS,
    DEFAULT_COMMON_ADDRESS,
    DEFAULT_PORT,
    DOMAIN,
    MAX_COMMON_ADDRESS,
    MAX_PORT,
    MIN_COMMON_ADDRESS,
    MIN_PORT,
)
from .options_flow import Iec104OptionsFlow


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

"""Config flow for the IEC 60870-5-104 integration."""

from __future__ import annotations

import socket
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PORT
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
        """Choose port and common address; the port must be free."""
        errors: dict[str, str] = {}
        if user_input is not None:
            port, common_address = self._validate(user_input, errors)
            if not errors:
                # Only one server may listen on a given TCP port.
                await self.async_set_unique_id(f"port_{port}")
                self._abort_if_unique_id_configured()
                await self._check_port(None, port, errors)
            if not errors:
                return self.async_create_entry(
                    title=default_title(port, common_address),
                    data={CONF_PORT: port, CONF_COMMON_ADDRESS: common_address},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change port, common address or bind address of a server."""
        entry = self._get_reconfigure_entry()
        current_host = entry.options.get(CONF_HOST) or entry.data.get(CONF_HOST) or ""
        errors: dict[str, str] = {}
        if user_input is not None:
            port, common_address = self._validate(user_input, errors)
            host = str(user_input.get(CONF_HOST) or "").strip()
            old_port = int(entry.data[CONF_PORT])
            if not errors and port != old_port:
                await self.async_set_unique_id(f"port_{port}")
                self._abort_if_unique_id_configured()
            if not errors and port != old_port:
                await self._check_port(host or None, port, errors)
            elif not errors and host and host != current_host:
                # The running server holds the port: only resolve the host.
                try:
                    await self.hass.async_add_executor_job(
                        socket.getaddrinfo, host, port
                    )
                except socket.gaierror:
                    errors[CONF_HOST] = "invalid_host"
            if not errors:
                old_title = default_title(old_port, entry.data[CONF_COMMON_ADDRESS])
                data = {k: v for k, v in entry.data.items() if k != CONF_HOST} | {
                    CONF_PORT: port,
                    CONF_COMMON_ADDRESS: common_address,
                }
                options = {k: v for k, v in entry.options.items() if k != CONF_HOST}
                if host:
                    options[CONF_HOST] = host
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=f"port_{port}",
                    # A title the user changed is kept.
                    title=default_title(port, common_address)
                    if entry.title == old_title
                    else entry.title,
                    data=data,
                    options=options,
                )
        defaults = user_input or {
            CONF_PORT: entry.data[CONF_PORT],
            CONF_COMMON_ADDRESS: entry.data[CONF_COMMON_ADDRESS],
            CONF_HOST: current_host,
        }
        schema = _user_schema(defaults).extend(
            {vol.Optional(CONF_HOST): selector.TextSelector()}
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_HOST: defaults.get(CONF_HOST, "")}
            ),
            errors=errors,
        )

    @staticmethod
    def _validate(
        user_input: dict[str, Any], errors: dict[str, str]
    ) -> tuple[int, int]:
        port = int(user_input[CONF_PORT])
        common_address = int(user_input[CONF_COMMON_ADDRESS])
        if not MIN_PORT <= port <= MAX_PORT:
            errors[CONF_PORT] = "invalid_port"
        if not MIN_COMMON_ADDRESS <= common_address <= MAX_COMMON_ADDRESS:
            errors[CONF_COMMON_ADDRESS] = "invalid_common_address"
        return port, common_address

    async def _check_port(
        self, host: str | None, port: int, errors: dict[str, str]
    ) -> None:
        """Set an error if the server could not listen on host and port."""
        try:
            await self.hass.async_add_executor_job(probe_listen, host, port)
        except socket.gaierror:
            errors[CONF_HOST] = "invalid_host"
        except OSError:
            errors[CONF_PORT] = "port_in_use"


def default_title(port: int, common_address: int) -> str:
    """Return the title of a new entry."""
    return f"IEC 104 server :{port} (CA {common_address})"


def probe_listen(host: str | None, port: int) -> None:
    """Bind and close a listening socket like the server does (blocking).

    Without a host, all IPv4 and (if available) IPv6 addresses are tried.

    Raises:
        OSError: if the address is in use or not available.

    """
    if host:
        families = {info[0] for info in socket.getaddrinfo(host, port)}
        for family in families:
            with socket.create_server((host, port), family=family):
                pass
    elif socket.has_dualstack_ipv6():
        with socket.create_server(
            ("", port), family=socket.AF_INET6, dualstack_ipv6=True
        ):
            pass
    else:
        with socket.create_server(("", port)):
            pass

"""Glue between Home Assistant and the protocol stack."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC
from typing import Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .commands import service_call
from .const import CONF_ALLOWED_CLIENTS, CONF_LOCAL_TIME
from .converters import state_to_iec
from .datapoints import Datapoint
from .iec104proto.server import Iec104Server, ServerConfig, parse_networks
from .iec104proto.session import ApciParameters
from .iec104proto.station import CommandRequest, ControlledStation, StationConfig

_LOGGER = logging.getLogger(__name__)


class Iec104Hub:
    """Owns the server and station of one config entry.

    StateBridge: entity state changes are converted and written into the
    station's process image, which sends them spontaneously.
    CommandBridge: commands from the SCADA become service calls; the
    station confirms them once the call returns.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        port: int,
        common_address: int,
        host: str | None = None,
        *,
        datapoints: Iterable[Datapoint] = (),
        options: Mapping[str, Any] | None = None,
    ) -> None:
        """Create the hub; call :meth:`async_start`.

        ``host`` is the bind address; None listens on all interfaces.
        ``options`` are the entry options (keys in const.py, named like the
        protocol parameters). Raises ValueError if a value is invalid.
        """
        options = options or {}

        def pick(*names: str) -> dict[str, Any]:
            return {name: options[name] for name in names if name in options}

        self.hass = hass
        self.common_address = common_address
        points = list(datapoints)
        self.datapoints = [dp for dp in points if not dp.is_command]
        self.commands = {dp.ioa: dp for dp in points if dp.is_command}
        self._by_entity: dict[str, list[Datapoint]] = defaultdict(list)
        self._unsub: Callable[[], None] | None = None
        self._started = False
        clients = str(options.get(CONF_ALLOWED_CLIENTS, "")).split(",")
        self.server = Iec104Server(
            ServerConfig(
                port=port,
                host=host,
                apci=ApciParameters(**pick("k", "w", "t1", "t2", "t3")),
                allowed_clients=parse_networks([c for c in clients if c.strip()]),
                **pick("max_connections"),
            )
        )
        local = options.get(CONF_LOCAL_TIME, False)
        self.station = ControlledStation(
            StationConfig(
                common_address,
                groups=tuple(self.server.groups),
                timezone=dt_util.get_default_time_zone() if local else UTC,
                **pick(
                    "send_end_of_init",
                    "apply_clock_offset",
                    "reject_qualifier",
                    "select_timeout",
                ),
            ),
            [dp.point_config() for dp in self.datapoints],
            commands=[dp.command_config() for dp in self.commands.values()],
            on_command=self._async_command,
        )
        self.server.handler = self.station
        self._index()

    @property
    def all_datapoints(self) -> list[Datapoint]:
        """Return monitoring and command points, sorted by IOA."""
        points = [*self.datapoints, *self.commands.values()]
        return sorted(points, key=lambda dp: dp.ioa)

    def _index(self) -> None:
        self._by_entity = defaultdict(list)
        for dp in self.datapoints:
            self._by_entity[dp.entity_id].append(dp)

    def _load_state(self, dp: Datapoint, *, spontaneous: bool) -> None:
        state = self.hass.states.get(dp.entity_id)
        value, quality = state_to_iec(dp, state)
        time = state.last_updated if state else None
        self.station.update(dp.ioa, value, quality, time, spontaneous=spontaneous)

    def _subscribe(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._by_entity:
            self._unsub = async_track_state_change_event(
                self.hass, list(self._by_entity), self._state_changed
            )

    @callback
    def set_datapoints(self, points: Iterable[Datapoint]) -> None:
        """Replace the data points at runtime; connections stay open.

        New points take the current entity state silently (the SCADA learns
        them with the next interrogation). Changed points that already
        existed are re-evaluated and sent spontaneously if their value or
        quality changes.

        Raises:
            ValueError: if the list is invalid; nothing is changed then.

        """
        points = list(points)
        monitor = [dp for dp in points if not dp.is_command]
        commands = {dp.ioa: dp for dp in points if dp.is_command}
        self.station.set_points(
            [dp.point_config() for dp in monitor],
            [dp.command_config() for dp in commands.values()],
        )
        previous = {dp.ioa: dp for dp in self.datapoints}
        self.datapoints, self.commands = monitor, commands
        self._index()
        if not self._started:
            return
        for dp in monitor:
            before = previous.get(dp.ioa)
            if before == dp:
                continue
            if before is not None and self.hass.states.get(dp.entity_id) is None:
                # Renamed entity whose new state is not there yet: keep the
                # last value instead of flashing IV; the state event follows.
                continue
            self._load_state(dp, spontaneous=before is not None)
        self._subscribe()

    async def async_start(self) -> None:
        """Load current states, start the server and follow state changes.

        Raises OSError if the port cannot be bound.
        """
        for dp in self.datapoints:
            self._load_state(dp, spontaneous=False)
        await self.server.start()
        self.station.start()
        self._started = True
        self._subscribe()

    async def async_stop(self) -> None:
        """Stop following states, stop the server and close all connections."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._started = False
        self.station.stop()
        await self.server.stop()

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        time = new_state.last_updated if new_state else None
        for dp in self._by_entity.get(event.data["entity_id"], ()):
            value, quality = state_to_iec(dp, new_state)
            self.station.update(dp.ioa, value, quality, time)

    async def _async_command(self, request: CommandRequest) -> None:
        dp = self.commands.get(request.ioa)
        if dp is None:  # removed while the command was queued
            raise HomeAssistantError(f"command point {request.ioa} was removed")
        domain, service, data = service_call(dp, request)
        await self.hass.services.async_call(
            domain, service, data, blocking=True, target={"entity_id": dp.entity_id}
        )

    @property
    def last_error(self) -> str | None:
        """Return the most recent server or command error."""
        server, station = self.server.statistics, self.station.statistics
        if (station.last_error_time or 0) > (server.last_error_time or 0):
            return station.last_error
        return server.last_error

    def diagnostics(self) -> dict[str, Any]:
        """Return server and station state for the diagnostics platform."""
        stats = self.server.statistics
        station = self.station.statistics
        return {
            "serving": self.server.is_serving,
            "port": self.server.port,
            "connections_accepted": stats.connections_accepted,
            "connections_rejected": stats.connections_rejected,
            "connections_closed": stats.connections_closed,
            "last_error": self.last_error,
            "station": {
                "datapoints": len(self.datapoints),
                "commands": len(self.commands),
                "commands_executed": station.commands,
                "commands_failed": station.commands_failed,
                "interrogations": station.interrogations,
                "events_sent": station.events_sent,
                "events_buffered": self.station.events_buffered,
                "buffer_overflows": station.buffer_overflows,
                "asdus_rejected": station.asdus_rejected,
                "clock_deviation_s": station.clock_deviation,
            },
            "groups": {
                name: {
                    "connections": [
                        {
                            "state": conn.state.value,
                            "active": group.active is conn,
                            "counters": {
                                "rx_i": conn.counters.rx_i,
                                "tx_i": conn.counters.tx_i,
                                "rx_s": conn.counters.rx_s,
                                "tx_s": conn.counters.tx_s,
                                "rx_u": conn.counters.rx_u,
                                "tx_u": conn.counters.tx_u,
                            },
                        }
                        for conn in group.connections
                    ],
                }
                for name, group in self.server.groups.items()
            },
        }

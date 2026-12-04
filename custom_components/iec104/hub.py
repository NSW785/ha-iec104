"""Glue between Home Assistant and the protocol stack."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event

from .commands import service_call
from .converters import state_to_iec
from .datapoints import Datapoint
from .iec104proto.server import Iec104Server, ServerConfig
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
        datapoints: Iterable[Datapoint] = (),
    ) -> None:
        """Create the hub; call :meth:`async_start`.

        ``host`` is the bind address; None listens on all interfaces.
        Raises ValueError if a data point is invalid.
        """
        self.hass = hass
        self.common_address = common_address
        self.datapoints = [dp for dp in datapoints if not dp.is_command]
        self.commands = {dp.ioa: dp for dp in datapoints if dp.is_command}
        self.server = Iec104Server(ServerConfig(port=port, host=host))
        self.station = ControlledStation(
            StationConfig(common_address, groups=tuple(self.server.groups)),
            [dp.point_config() for dp in self.datapoints],
            commands=[dp.command_config() for dp in self.commands.values()],
            on_command=self._async_command,
        )
        self.server.handler = self.station
        self._by_entity: dict[str, list[Datapoint]] = defaultdict(list)
        for dp in self.datapoints:
            self._by_entity[dp.entity_id].append(dp)
        self._unsub: Callable[[], None] | None = None

    async def async_start(self) -> None:
        """Load current states, start the server and follow state changes.

        Raises OSError if the port cannot be bound.
        """
        for dp in self.datapoints:
            state = self.hass.states.get(dp.entity_id)
            value, quality = state_to_iec(dp, state)
            time = state.last_updated if state else None
            self.station.update(dp.ioa, value, quality, time, spontaneous=False)
        await self.server.start()
        self.station.start()
        if self._by_entity:
            self._unsub = async_track_state_change_event(
                self.hass, list(self._by_entity), self._state_changed
            )

    async def async_stop(self) -> None:
        """Stop following states, stop the server and close all connections."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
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
        dp = self.commands[request.ioa]
        domain, service, data = service_call(dp, request)
        await self.hass.services.async_call(
            domain, service, data, blocking=True, target={"entity_id": dp.entity_id}
        )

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
            "last_error": stats.last_error,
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

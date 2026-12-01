"""End-to-end: real HA setup, raw TCP client acting as SCADA.

M3 acceptance: GI returns all points; a state change produces a COT 3 frame
with the correct bytes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iec104.const import CONF_COMMON_ADDRESS, DOMAIN
from custom_components.iec104.datapoints import Datapoint
from custom_components.iec104.hub import Iec104Hub
from custom_components.iec104.iec104proto import asdu as codec
from custom_components.iec104.iec104proto.apci import (
    FrameParser,
    IFrame,
    UFrame,
    UFunction,
    encode,
)
from custom_components.iec104.iec104proto.asdu import (
    Asdu,
    DoublePoint,
    FloatValue,
    ScaledValue,
    SinglePoint,
)
from custom_components.iec104.iec104proto.cp56 import Cp56Time
from custom_components.iec104.iec104proto.types import (
    Cot,
    DoublePointValue,
    Quality,
    TypeID,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

DATAPOINTS = [
    Datapoint(100, "M_SP_NA_1", "binary_sensor.door"),
    Datapoint(101, "M_SP_NA_1", "binary_sensor.window", timestamp=True),
    Datapoint(200, "M_DP_NA_1", "cover.gate"),
    Datapoint(300, "M_ME_NC_1", "sensor.power", scale=0.001),
    Datapoint(301, "M_ME_NB_1", "climate.office", attribute="current_temperature"),
    Datapoint(302, "M_ME_NC_1", "sensor.missing"),
]


class Scada:
    """Raw APCI client: STARTDT, I-frames with sequence numbers, ASDU decoding."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.parser = FrameParser()
        self.vs = self.vr = 0

    async def frame(self) -> IFrame | UFrame:
        async with asyncio.timeout(5):
            while (frame := self.parser.next_frame()) is None:
                self.parser.feed(await self.reader.read(4096))
        assert isinstance(frame, IFrame | UFrame), frame
        if isinstance(frame, IFrame):
            self.vr = (frame.send_seq + 1) % 32768
        return frame

    async def asdu(self) -> Asdu:
        frame = await self.frame()
        assert isinstance(frame, IFrame)
        return codec.decode(frame.asdu)

    async def raw_asdu(self) -> bytes:
        frame = await self.frame()
        assert isinstance(frame, IFrame)
        return frame.asdu

    def send(self, asdu: bytes) -> None:
        self.writer.write(encode(IFrame(self.vs, self.vr, asdu)))
        self.vs += 1


@pytest.fixture
async def scada(hass: HomeAssistant) -> AsyncGenerator[tuple[Scada, Iec104Hub]]:
    hass.states.async_set("binary_sensor.door", "off")
    hass.states.async_set("binary_sensor.window", "on")
    hass.states.async_set("cover.gate", "opening")
    hass.states.async_set("sensor.power", "12500")
    hass.states.async_set("climate.office", "heat", {"current_temperature": 21.4})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_PORT: 0, CONF_COMMON_ADDRESS: 7, CONF_HOST: "127.0.0.1"},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.iec104.async_load_datapoints", return_value=DATAPOINTS
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    hub: Iec104Hub = entry.runtime_data
    reader, writer = await asyncio.open_connection("127.0.0.1", hub.server.port)
    client = Scada(reader, writer)
    writer.write(encode(UFrame(UFunction.STARTDT_ACT)))
    assert await client.frame() == UFrame(UFunction.STARTDT_CON)
    assert (await client.asdu()).type_id is TypeID.M_EI_NA_1
    yield client, hub
    writer.close()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_general_interrogation_returns_all_points(
    scada: tuple[Scada, Iec104Hub],
) -> None:
    client, _ = scada
    client.send(bytes.fromhex("64 01 06 00 07 00 00 00 00 14"))
    assert await client.raw_asdu() == bytes.fromhex("64 01 07 00 07 00 00 00 00 14")
    received = [await client.asdu() for _ in range(4)]
    assert await client.raw_asdu() == bytes.fromhex("64 01 0a 00 07 00 00 00 00 14")
    assert [(a.type_id, a.cot, a.common_address) for a in received] == [
        (TypeID.M_SP_NA_1, Cot.INTERROGATED_STATION, 7),
        (TypeID.M_DP_NA_1, Cot.INTERROGATED_STATION, 7),
        (TypeID.M_ME_NB_1, Cot.INTERROGATED_STATION, 7),
        (TypeID.M_ME_NC_1, Cot.INTERROGATED_STATION, 7),
    ]
    assert [o for a in received for o in a.objects] == [
        SinglePoint(100, False),
        SinglePoint(101, True),
        DoublePoint(200, DoublePointValue.INTERMEDIATE),
        ScaledValue(301, 21),
        FloatValue(300, 12.5),
        FloatValue(302, 0.0, Quality.IV),  # entity does not exist
    ]


async def test_state_change_sends_spontaneous_frame(
    hass: HomeAssistant, scada: tuple[Scada, Iec104Hub]
) -> None:
    client, hub = scada
    hass.states.async_set("sensor.power", "20000")  # * 0.001 = 20.0 = 0x41a00000
    assert await client.raw_asdu() == bytes.fromhex(
        "0d 01 03 00 07 00 2c 01 00 00 00 a0 41 00"
    )
    hass.states.async_set("binary_sensor.door", "on")
    assert await client.raw_asdu() == bytes.fromhex("01 01 03 00 07 00 64 00 00 01")

    hass.states.async_set("binary_sensor.window", "off")
    state = hass.states.get("binary_sensor.window")
    assert state is not None
    time = Cp56Time.from_datetime(state.last_updated)
    assert (
        await client.raw_asdu()
        == bytes.fromhex("1e 01 03 00 07 00 65 00 00 00") + time.encode()
    )

    hass.states.async_set("cover.gate", "unavailable")
    assert await client.asdu() == Asdu(
        TypeID.M_DP_NA_1,
        Cot.SPONTANEOUS,
        7,
        (DoublePoint(200, DoublePointValue.INTERMEDIATE, Quality.IV),),
    )
    hass.states.async_remove("binary_sensor.door")
    assert (await client.asdu()).objects == (SinglePoint(100, True, Quality.IV),)

    # An unrelated attribute change does not produce a frame.
    hass.states.async_set(
        "climate.office", "heat", {"current_temperature": 21.4, "x": 1}
    )
    hass.states.async_set("climate.office", "heat", {"current_temperature": 23})
    assert (await client.asdu()).objects == (ScaledValue(301, 23),)
    assert hub.diagnostics()["station"]["events_sent"] == 6


async def test_events_are_buffered_until_startdt(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.door", "off")
    hub = Iec104Hub(hass, 0, 7, "127.0.0.1", [DATAPOINTS[0]])
    await hub.async_start()
    hass.states.async_set("binary_sensor.door", "on")
    await hass.async_block_till_done()
    assert hub.station.events_buffered == 1
    await hub.async_stop()

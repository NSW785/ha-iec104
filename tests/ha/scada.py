"""Raw APCI test client acting as SCADA against a real HA setup."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from unittest.mock import patch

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
from custom_components.iec104.iec104proto.asdu import Asdu
from custom_components.iec104.iec104proto.types import TypeID

COMMON_ADDRESS = 7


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
        return codec.decode(await self.raw_asdu())

    async def raw_asdu(self) -> bytes:
        frame = await self.frame()
        assert isinstance(frame, IFrame)
        return frame.asdu

    def send(self, asdu: bytes) -> None:
        self.writer.write(encode(IFrame(self.vs, self.vr, asdu)))
        self.vs += 1


@asynccontextmanager
async def connected_scada(
    hass: HomeAssistant, datapoints: Sequence[Datapoint]
) -> AsyncGenerator[tuple[Scada, Iec104Hub]]:
    """Set up an entry with ``datapoints``, connect and start data transfer."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_PORT: 0,
            CONF_COMMON_ADDRESS: COMMON_ADDRESS,
            CONF_HOST: "127.0.0.1",
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.iec104.async_load_datapoints", return_value=list(datapoints)
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    hub: Iec104Hub = entry.runtime_data
    reader, writer = await asyncio.open_connection("127.0.0.1", hub.server.port)
    client = Scada(reader, writer)
    writer.write(encode(UFrame(UFunction.STARTDT_ACT)))
    assert await client.frame() == UFrame(UFunction.STARTDT_CON)
    assert (await client.asdu()).type_id is TypeID.M_EI_NA_1
    try:
        yield client, hub
    finally:
        writer.close()
        assert await hass.config_entries.async_unload(entry.entry_id)

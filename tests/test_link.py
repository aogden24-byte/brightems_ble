"""Bluetooth link tests with a fake station behind a fake bleak client."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant

from custom_components.brightems_ble import ble
from custom_components.brightems_ble import protocol as p
from custom_components.brightems_ble.ble import BrightEmsLink

from .test_protocol import AFERIY_HOLDING, AFERIY_INPUT, _frame


class FakeChar:
    def __init__(self, uuid: str, properties: list[str]) -> None:
        self.uuid = uuid
        self.properties = properties


class FakeServices:
    def __init__(self, layout) -> None:
        self.layout = layout
        service, write, notify = layout
        self._chars = {
            write: FakeChar(write, ["write-without-response", "write"]),
            notify: FakeChar(notify, ["notify"]),
        }

    def get_characteristic(self, uuid: str):
        return self._chars.get(uuid)

    def __iter__(self):
        return iter([type("S", (), {"uuid": self.layout[0]})()])


class FakeStation:
    """Answers reads with captured registers, echoes writes, refuses on demand, splits replies by MTU."""

    def __init__(self, layout=p.GATT_LAYOUTS[0], mtu_chunk: int = 20, silent: bool = False) -> None:
        self.services = FakeServices(layout)
        self.callback = None
        self.mtu_chunk = mtu_chunk
        self.silent = silent
        self.refuse_writes = False
        self.writes: list[tuple[int, int]] = []
        self.holding = list(AFERIY_HOLDING)
        self.disconnected = False
        self.loop = asyncio.get_running_loop()

    async def start_notify(self, uuid, callback):
        self.callback = callback

    async def disconnect(self):
        self.disconnected = True

    def _reply(self, data: bytes) -> None:
        for i in range(0, len(data), self.mtu_chunk):
            self.loop.call_soon(self.callback, None, bytearray(data[i : i + self.mtu_chunk]))

    async def write_gatt_char(self, char, data: bytes, response: bool = False):
        assert response is False  # write-without-response characteristic
        if self.silent:
            return
        fc = data[1]
        if fc == p.FC_READ_INPUT:
            self._reply(_frame(fc, AFERIY_INPUT))
        elif fc == p.FC_READ_HOLDING:
            self._reply(_frame(fc, self.holding))
        elif fc == p.FC_WRITE:
            if self.refuse_writes:
                body = bytes((0x11, 0x86, 0x02))
                crc = p.crc16(body)
                self._reply(body + bytes((crc >> 8, crc & 0xFF)))
                return
            reg, value = data[2] << 8 | data[3], data[4] << 8 | data[5]
            self.writes.append((reg, value))
            self.holding[reg] = value
            self._reply(bytes(data))


def _link(hass: HomeAssistant, calls: list[int]) -> BrightEmsLink:
    return BrightEmsLink(
        hass, "dc:1e:d5:e4:5d:d6", "Test", lambda: calls.append(1), scan_interval=0.05, settings_interval=0.1
    )


def _attach(link: BrightEmsLink, station: FakeStation) -> None:
    link._client = station
    link.layout = link._find_layout(station)
    link._write_char = station.services.get_characteristic(link.layout[1])
    link._write_with_response = False


async def test_reads_reassemble_small_mtu(hass: HomeAssistant) -> None:
    calls: list[int] = []
    link = _link(hass, calls)
    station = FakeStation(mtu_chunk=20)
    _attach(link, station)
    await station.start_notify(None, link._on_notify)
    await link.read(p.FC_READ_HOLDING)
    await link.read(p.FC_READ_INPUT)
    assert link.holding_regs == AFERIY_HOLDING and link.input_regs == AFERIY_INPUT
    assert link.assembler_stats["crc_errors"] == 0 and len(calls) == 2


async def test_write_echo_then_refresh(hass: HomeAssistant) -> None:
    link = _link(hass, [])
    station = FakeStation(mtu_chunk=200)
    _attach(link, station)
    await station.start_notify(None, link._on_notify)
    await link.read(p.FC_READ_HOLDING)
    with patch("asyncio.sleep"):
        await link.write_register(67, 900)
    assert station.writes == [(67, 900)]
    assert link.holding_regs[67] == 900  # re-read after the write


async def test_refused_and_blocked_writes(hass: HomeAssistant) -> None:
    link = _link(hass, [])
    station = FakeStation(mtu_chunk=200)
    _attach(link, station)
    await station.start_notify(None, link._on_notify)
    with pytest.raises(p.WriteRefused):
        await link.write_register(68, 0)  # never leaves Home Assistant
    with pytest.raises(p.WriteRefused):
        await link.write_register(20, 10)  # unit maximum not read yet
    station.refuse_writes = True
    with pytest.raises(p.ProtocolError):
        await link.write_register(26, 1)
    assert station.writes == [] and link.stats["refused"] == 1


async def test_alternate_gatt_layout(hass: HomeAssistant) -> None:
    link = _link(hass, [])
    station = FakeStation(layout=p.GATT_LAYOUTS[2])
    assert link._find_layout(station) == p.GATT_LAYOUTS[2]


async def test_session_polls_then_reconnects_on_silence(hass: HomeAssistant) -> None:
    calls: list[int] = []
    link = _link(hass, calls)
    station = FakeStation(mtu_chunk=64)

    async def connect(*args, **kwargs):
        return station

    with patch.object(ble, "establish_connection", connect), patch.object(ble, "RESPONSE_TIMEOUT", 0.05):
        task = asyncio.create_task(link._session(object()))
        await asyncio.sleep(0.3)
        assert link.connected and link.input_regs == AFERIY_INPUT and link.holding_regs is not None
        station.silent = True  # station stops answering: three missed reads end the session
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(task, 2)
    assert station.disconnected
    assert link.stats["timeouts"] >= 3


async def test_late_echo_does_not_answer_another_write(hass: HomeAssistant) -> None:
    """A delayed echo of write A must not be taken as the reply to write B."""
    link = _link(hass, [])
    station = FakeStation(mtu_chunk=200)
    _attach(link, station)
    await station.start_notify(None, link._on_notify)
    await link.read(p.FC_READ_HOLDING)
    station.silent = True
    late_echo = p.build_write(26, 0, None)

    async def deliver_late():
        await asyncio.sleep(0.01)
        link._on_notify(None, bytearray(late_echo))

    with patch.object(ble, "RESPONSE_TIMEOUT", 0.1):
        hass.async_create_task(deliver_late())
        with pytest.raises(TimeoutError):
            await link.write_register(24, 1)


async def test_disconnect_during_write_raises_bleak_error(hass: HomeAssistant) -> None:
    from bleak.exc import BleakError

    link = _link(hass, [])
    station = FakeStation(mtu_chunk=200)
    station.silent = True
    _attach(link, station)
    await station.start_notify(None, link._on_notify)
    link.holding_regs = list(AFERIY_HOLDING)

    async def drop():
        await asyncio.sleep(0.01)
        for future, _m in link._pending.values():
            future.set_exception(BleakError("disconnected"))

    hass.async_create_task(drop())
    with pytest.raises(BleakError):
        await link.write_register(24, 1)


async def test_exchange_rechecks_raw_writes(hass: HomeAssistant) -> None:
    link = _link(hass, [])
    station = FakeStation()
    _attach(link, station)
    with pytest.raises(p.WriteRefused):
        await link._exchange(p.build_write_unchecked(68, 0), p.FC_WRITE, lambda f: True)
    assert station.writes == []


async def test_float_and_bool_values_refused(hass: HomeAssistant) -> None:
    link = _link(hass, [])
    _attach(link, FakeStation())
    for value in (1.0, True, 59.9):
        with pytest.raises(p.WriteRefused):
            await link.write_register(24, value)

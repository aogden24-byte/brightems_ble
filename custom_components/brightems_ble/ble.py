"""Bluetooth link to one BrightEMS power station.

Uses Home Assistant's Bluetooth stack, so it works through a local adapter or
any ESPHome Bluetooth proxy that allows active connections. Keeps one
connection open, polls live data and settings, and performs allowlisted writes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time
from typing import Any
import warnings

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from . import protocol as p
from .const import CONNECTION_AUTO

_LOGGER = logging.getLogger(__name__)

RESPONSE_TIMEOUT = 5.0
MAX_MISSED = 3  # consecutive unanswered reads before reconnecting
RETRY_MIN, RETRY_MAX = 10, 300
NOT_SEEN_WAIT = 30


@callback
def scanners_seeing(hass: HomeAssistant, address: str) -> list[tuple[str, str, int]]:
    """[(source, name, rssi)] of connectable adapters/proxies that currently see the station."""
    out = [
        (dev.scanner.source, dev.scanner.name, dev.advertisement.rssi)
        for dev in bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)
    ]
    return sorted(out, key=lambda item: -item[2])


class BrightEmsLink:
    """Owns the connection and turns notifications into decoded data."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        on_data: Callable[[], None],
        *,
        connection: str = CONNECTION_AUTO,
        scan_interval: float = 5,
        settings_interval: float = 30,
    ) -> None:
        self.hass = hass
        self.address = address.upper()
        self.name = name
        self._on_data = on_data
        self.connection = connection or CONNECTION_AUTO
        self.scan_interval = scan_interval
        self.settings_interval = settings_interval

        self.connected = False
        self.via: str | None = None
        self.rssi: int | None = None
        self.mtu: int | None = None
        self.layout: tuple[str, str, str] | None = None
        self.input_regs: list[int] | None = None
        self.holding_regs: list[int] | None = None
        self.input_time: float | None = None
        self.holding_time: float | None = None
        self.last_error: str | None = None
        self.stats = {"connects": 0, "timeouts": 0, "refused": 0, "frames": 0}

        self._client: BleakClientWithServiceCache | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._write_with_response = False
        self._assembler = p.FrameAssembler()
        # function code -> (future, does this frame answer the request?)
        self._pending: dict[int, tuple[asyncio.Future[p.Frame], Callable[[p.Frame], bool]]] = {}
        self._request_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._disconnected = asyncio.Event()
        self._settings_due = asyncio.Event()
        self._stopping = False

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._task = self.hass.async_create_background_task(self._run(), f"brightems_ble {self.address}")

    async def stop(self) -> None:
        self._stopping = True
        self._disconnected.set()
        if self._client:
            with contextlib.suppress(BleakError):
                await self._client.disconnect()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise asyncio.CancelledError

    # ------------------------------------------------------------------ connection

    def _pick_device(self):
        if self.connection == CONNECTION_AUTO:
            device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
            info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
            if info:
                self.rssi = info.rssi
                scanner = bluetooth.async_scanner_by_source(self.hass, info.source)
                self.via = scanner.name if scanner else info.source
            return device
        for dev in bluetooth.async_scanner_devices_by_address(self.hass, self.address, connectable=True):
            if dev.scanner.source == self.connection:
                self.via, self.rssi = dev.scanner.name, dev.advertisement.rssi
                return dev.ble_device
        return None

    async def _run(self) -> None:
        delay = RETRY_MIN
        while not self._stopping:
            device = self._pick_device()
            if device is None:
                self.last_error = (
                    "not seen by any Bluetooth adapter or proxy"
                    if self.connection == CONNECTION_AUTO
                    else "the chosen Bluetooth proxy does not see the station"
                )
                await asyncio.sleep(NOT_SEEN_WAIT)
                continue
            connects = self.stats["connects"]
            try:
                await self._session(device)
            except (BleakError, TimeoutError) as err:
                self.last_error = str(err) or type(err).__name__
                _LOGGER.debug("%s: Bluetooth session ended: %s", self.name, self.last_error)
            except Exception as err:  # noqa: BLE001 - keep the loop alive
                self.last_error = repr(err)
                _LOGGER.exception("%s: unexpected Bluetooth error", self.name)
            self._set_connected(False)
            if self._stopping:
                break
            # A session that got as far as connecting resets the back-off.
            delay = RETRY_MIN if self.stats["connects"] > connects else min(delay * 2, RETRY_MAX)
            await asyncio.sleep(delay)

    async def _session(self, device) -> None:
        self._disconnected.clear()
        self._assembler.reset()

        def on_disconnect(client) -> None:
            # Ignore a late callback from a previous client.
            if self._client is None or client is self._client:
                self._disconnected.set()

        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            self.name,
            disconnected_callback=on_disconnect,
            max_attempts=3,
            ble_device_callback=lambda: (
                bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True) or device
            ),
        )
        self._client = client
        started = time.monotonic()
        reason = "closed by the station or the adapter"
        try:
            self.mtu = await self._negotiate_mtu(client)
            self.layout = self._find_layout(client)
            if self.layout is None:
                services = ", ".join(s.uuid for s in client.services)
                raise BleakError(f"no BrightEMS service found (services: {services})")
            _service, write_uuid, notify_uuid = self.layout
            self._write_char = client.services.get_characteristic(write_uuid)
            self._write_with_response = "write-without-response" not in (self._write_char.properties or [])
            await client.start_notify(notify_uuid, self._on_notify)
            self.stats["connects"] += 1
            self.last_error = None
            self._set_connected(True)
            _LOGGER.info(
                "%s: connected via %s (RSSI %s dBm, MTU %s, service %s)",
                self.name,
                self.via,
                self.rssi,
                self.mtu,
                self.layout[0][4:8],
            )
            await self._poll_loop()
        except (BleakError, TimeoutError) as err:
            reason = str(err) or type(err).__name__
            raise
        finally:
            self._client = None
            self._write_char = None
            for future, _matches in self._pending.values():
                if not future.done():
                    future.set_exception(BleakError("disconnected"))
            self._pending.clear()
            _LOGGER.info("%s: disconnected after %.0f s (%s)", self.name, time.monotonic() - started, reason)
            try:
                await client.disconnect()
            except BleakError:
                pass

    @staticmethod
    def _find_layout(client) -> tuple[str, str, str] | None:
        for layout in p.GATT_LAYOUTS:
            _service, write_uuid, notify_uuid = layout
            if client.services.get_characteristic(write_uuid) and client.services.get_characteristic(notify_uuid):
                return layout
        return None

    async def _negotiate_mtu(self, client) -> int:
        """Local BlueZ adapters need an explicit MTU exchange; proxies negotiate their own."""
        backend = getattr(client, "_backend", None)
        if backend is not None and hasattr(backend, "_acquire_mtu"):
            try:
                await backend._acquire_mtu()  # noqa: SLF001 - BlueZ only
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("%s: MTU exchange failed (%s)", self.name, err)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return getattr(client, "mtu_size", 0) or 23

    async def _poll_loop(self) -> None:
        missed = 0
        next_settings = 0.0
        while not self._disconnected.is_set():
            now = time.monotonic()
            reads = [p.FC_READ_INPUT]
            if now >= next_settings or self._settings_due.is_set():
                self._settings_due.clear()
                reads.insert(0, p.FC_READ_HOLDING)
                next_settings = now + self.settings_interval
            for function in reads:
                try:
                    await self.read(function)
                    missed = 0
                except TimeoutError:
                    missed += 1
                    self.stats["timeouts"] += 1
                    if missed >= MAX_MISSED:
                        raise TimeoutError(f"no reply to {missed} reads in a row") from None
            try:
                await asyncio.wait_for(self._disconnected.wait(), self.scan_interval)
            except TimeoutError:
                pass

    # ------------------------------------------------------------------ requests

    async def read(self, function: int) -> p.Frame:
        """Read registers 0-79 (holding or input) and wait for the matching reply."""
        return await self._exchange(
            p.build_read(function),
            function,
            lambda f: f.start == 0 and bool(f.registers) and len(f.registers) == p.REG_COUNT,
        )

    async def write_register(self, register: int, value: int) -> None:
        """Allowlisted write; refreshes settings and live data afterwards."""
        frame = p.build_write(register, value, self.holding_regs)  # raises WriteRefused
        reply = await self._exchange(
            frame,
            p.FC_WRITE,
            lambda f: f.write_register == register and f.write_value == value,
        )
        if reply.is_exception:
            self.stats["refused"] += 1
            raise p.ProtocolError(f"the station refused the write (Modbus exception {reply.exception_code})")
        _LOGGER.info("%s: wrote holding %s = %s", self.name, register, value)
        self._settings_due.set()
        await asyncio.sleep(0.5)
        for function in (p.FC_READ_HOLDING, p.FC_READ_INPUT):
            try:
                await self.read(function)
            except (TimeoutError, BleakError):
                break

    async def _exchange(self, frame: bytes, function: int, matches: Callable[[p.Frame], bool]) -> p.Frame:
        """Send one frame and wait for its reply. Only read() and write_register() call this."""
        if frame[1] == p.FC_WRITE:
            # Second gate: nothing reaches the station as a write without passing the allowlist.
            p.check_write((frame[2] << 8) | frame[3], (frame[4] << 8) | frame[5], self.holding_regs)
        async with self._request_lock:
            client, char = self._client, self._write_char
            if client is None or char is None:
                raise BleakError("not connected")
            future: asyncio.Future[p.Frame] = self.hass.loop.create_future()
            self._pending[function] = (future, matches)
            try:
                await client.write_gatt_char(char, frame, response=self._write_with_response)
                return await asyncio.wait_for(future, RESPONSE_TIMEOUT)
            finally:
                self._pending.pop(function, None)

    # ------------------------------------------------------------------ incoming

    def _on_notify(self, _sender: Any, data: bytearray) -> None:
        for frame in self._assembler.feed(bytes(data)):
            self.stats["frames"] += 1
            pending = self._pending.get(frame.function)
            if frame.is_exception:
                if pending and not pending[0].done():
                    pending[0].set_result(frame)
                continue
            if (
                frame.function in (p.FC_READ_INPUT, p.FC_READ_HOLDING)
                and frame.start == 0
                and frame.registers
                and len(frame.registers) >= 72
            ):
                if frame.function == p.FC_READ_INPUT:
                    self.input_regs, self.input_time = frame.registers, time.monotonic()
                else:
                    self.holding_regs, self.holding_time = frame.registers, time.monotonic()
                self._on_data()
            # A late reply to an earlier request (or a write echo for another register)
            # does not answer the one now waiting.
            if pending and not pending[0].done() and pending[1](frame):
                pending[0].set_result(frame)

    @callback
    def _set_connected(self, value: bool) -> None:
        if self.connected != value:
            self.connected = value
            self._on_data()

    @property
    def assembler_stats(self) -> dict[str, int]:
        return {"crc_errors": self._assembler.crc_errors, "dropped_bytes": self._assembler.dropped_bytes}

"""Coordinator: merges decoded live data and settings for the entities."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import protocol as p
from .ble import BrightEmsLink
from .const import (
    CONF_CONNECTION,
    CONF_SCAN_INTERVAL,
    CONF_SETTINGS_INTERVAL,
    CONNECTION_AUTO,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SETTINGS_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class BrightEmsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Push-driven: the Bluetooth link calls back whenever a frame is decoded."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title)
        self.address: str = entry.unique_id
        opts = entry.options
        self.scan_interval = float(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self.link = BrightEmsLink(
            hass,
            self.address,
            entry.title,
            self._on_link_data,
            connection=opts.get(CONF_CONNECTION, CONNECTION_AUTO),
            scan_interval=self.scan_interval,
            settings_interval=float(opts.get(CONF_SETTINGS_INTERVAL, DEFAULT_SETTINGS_INTERVAL)),
        )
        self._device_updated = False
        self.data = {}

    async def async_start(self) -> None:
        self.link.start()
        # Re-check freshness so entities go unavailable when the station falls silent.
        self.config_entry.async_on_unload(async_track_time_interval(self.hass, self._tick, timedelta(seconds=15)))

    async def async_stop(self) -> None:
        await self.link.stop()

    @callback
    def _tick(self, _now) -> None:
        self.async_update_listeners()

    @property
    def fresh(self) -> bool:
        """Live data received recently enough to trust."""
        t = self.link.input_time
        return t is not None and time.monotonic() - t < max(30.0, 4 * self.scan_interval)

    @callback
    def _on_link_data(self) -> None:
        data: dict[str, Any] = {}
        if self.link.holding_regs:
            try:
                data.update(p.decode_holding(self.link.holding_regs))
            except p.ProtocolError as err:
                _LOGGER.debug("%s: %s", self.name, err)
        if self.link.input_regs:
            try:
                data.update(p.decode_input(self.link.input_regs))
            except p.ProtocolError as err:
                _LOGGER.debug("%s: %s", self.name, err)
        max_ac = data.get("ac_charge_max_power")
        data["ac_charge_level_watts"] = p.charge_level_watts(data.get("ac_charge_level_active"), max_ac)
        data["ac_charge_level_setting_watts"] = p.charge_level_watts(data.get("ac_charge_level"), max_ac)
        data["ble_rssi"] = self.link.rssi
        data["ble_via"] = self.link.via
        if self.link.holding_regs and not self._device_updated:
            self._update_device(data)
        self.async_set_updated_data(data)

    @callback
    def _update_device(self, data: dict[str, Any]) -> None:
        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={(DOMAIN, self.address)})
        if device is None:
            return
        self._device_updated = True
        registry.async_update_device(
            device.id,
            model=model_name(data),
            hw_version=data.get("hardware_id"),
            sw_version=" / ".join(
                f"{label} {data[key]}"
                for label, key in (
                    ("AC", "firmware_ac"),
                    ("BMS", "firmware_bms"),
                    ("PV", "firmware_pv"),
                    ("Panel", "firmware_panel"),
                )
                if data.get(key)
            )
            or None,
            serial_number=data.get("serial_number"),
        )


def model_name(data: dict[str, Any]) -> str:
    """'3840 Wh, 1500 W AC charging' from the station's own rated values."""
    parts = []
    if data.get("rated_capacity_wh"):
        parts.append(f"{data['rated_capacity_wh']} Wh")
    if data.get("ac_charge_max_power"):
        parts.append(f"{data['ac_charge_max_power']} W AC charging")
    return ", ".join(parts) or "Power station"

"""BrightEMS power stations over Bluetooth (FOSSiBOT, AFERIY, ABOK and other Sydpower-built units)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BrightEmsCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

type BrightEmsConfigEntry = ConfigEntry[BrightEmsCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: BrightEmsConfigEntry) -> bool:
    coordinator = BrightEmsCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.async_start()
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BrightEmsConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def _options_updated(hass: HomeAssistant, entry: BrightEmsConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)

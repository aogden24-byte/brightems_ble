"""Diagnostics: raw registers and link state, for reporting new models."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import BrightEmsConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: BrightEmsConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    link = coordinator.link
    data = dict(coordinator.data or {})
    data.pop("serial_number", None)
    return {
        "options": dict(entry.options),
        "link": {
            "connected": link.connected,
            "via": link.via,
            "rssi": link.rssi,
            "mtu": link.mtu,
            "gatt_layout": link.layout,
            "last_error": link.last_error,
            "stats": link.stats,
            "assembler": link.assembler_stats,
        },
        # Raw registers 0-79 so a new model's map can be checked against the protocol.
        "input_registers": link.input_regs,
        "holding_registers": [v for i, v in enumerate(link.holding_regs or []) if not 72 <= i <= 79],
        "decoded": data,
    }

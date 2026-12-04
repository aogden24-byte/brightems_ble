"""Shared write path: allowlist, error translation, refresh."""

from __future__ import annotations

from bleak.exc import BleakError

from homeassistant.exceptions import HomeAssistantError

from . import protocol as p
from .const import DOMAIN
from .coordinator import BrightEmsCoordinator


async def async_write(coordinator: BrightEmsCoordinator, register: int, value: int) -> None:
    link = coordinator.link
    if not link.connected:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="not_connected",
            translation_placeholders={"name": coordinator.name},
        )
    try:
        await link.write_register(register, value)
    except p.WriteRefused as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="write_refused",
            translation_placeholders={"reason": str(err)},
        ) from err
    except (p.ProtocolError, BleakError, TimeoutError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"reason": str(err) or type(err).__name__},
        ) from err

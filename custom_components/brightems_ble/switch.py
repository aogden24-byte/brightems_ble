"""Switches: outputs, key sound, silent charging, DC input mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BrightEmsConfigEntry
from .const import REG_AC, REG_AC_SILENT, REG_DC, REG_DC_INPUT_TYPE, REG_KEY_SOUND, REG_USB
from .entity import BrightEmsDescriptionMixin, BrightEmsEntity
from .write import async_write


@dataclass(frozen=True, kw_only=True)
class BrightEmsSwitchDescription(BrightEmsDescriptionMixin, SwitchEntityDescription):
    register: int


SWITCHES: tuple[BrightEmsSwitchDescription, ...] = (
    # Output state comes from live data (system state bits), not the setting echo.
    BrightEmsSwitchDescription(
        key="usb_output", translation_key="usb_output", register=REG_USB, device_class=SwitchDeviceClass.OUTLET
    ),
    BrightEmsSwitchDescription(
        key="dc_output", translation_key="dc_output", register=REG_DC, device_class=SwitchDeviceClass.OUTLET
    ),
    BrightEmsSwitchDescription(
        key="ac_output", translation_key="ac_output", register=REG_AC, device_class=SwitchDeviceClass.OUTLET
    ),
    BrightEmsSwitchDescription(
        key="ac_silent_charging",
        translation_key="ac_silent_charging",
        register=REG_AC_SILENT,
        entity_category=EntityCategory.CONFIG,
    ),
    BrightEmsSwitchDescription(
        key="key_sound", translation_key="key_sound", register=REG_KEY_SOUND, entity_category=EntityCategory.CONFIG
    ),
    # Holding 15: 0 = MPPT (PV), 1 = DC source (stops MPPT sweeping).
    BrightEmsSwitchDescription(
        key="dc_source_mode",
        translation_key="dc_source_mode",
        register=REG_DC_INPUT_TYPE,
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda d: None if "dc_input_type" not in d else d["dc_input_type"] == "dc_source",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BrightEmsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(BrightEmsSwitch(coordinator, d) for d in SWITCHES)


class BrightEmsSwitch(BrightEmsEntity, SwitchEntity):
    entity_description: BrightEmsSwitchDescription

    @property
    def is_on(self) -> bool | None:
        value = self.value
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await async_write(self.coordinator, self.entity_description.register, 1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await async_write(self.coordinator, self.entity_description.register, 0)

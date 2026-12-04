"""Selects: light mode, AC charge level."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BrightEmsConfigEntry
from .const import REG_AC_CHARGE_LEVEL, REG_LIGHT
from .entity import BrightEmsDescriptionMixin, BrightEmsEntity
from .write import async_write

LIGHT_OPTIONS = ["off", "on", "sos", "flash"]
LEVEL_OPTIONS = ["level_1", "level_2", "level_3", "level_4", "level_5"]


@dataclass(frozen=True, kw_only=True)
class BrightEmsSelectDescription(BrightEmsDescriptionMixin, SelectEntityDescription):
    register: int
    first_value: int = 0  # register value of the first option


SELECTS: tuple[BrightEmsSelectDescription, ...] = (
    BrightEmsSelectDescription(
        key="light_mode",
        translation_key="light_mode",
        register=REG_LIGHT,
        options=LIGHT_OPTIONS,
    ),
    # Holding 13. On stations with a physical charge-level knob (AFERIY P310, FOSSiBOT F3600 Pro)
    # the knob overrides this within a second, so it is disabled by default.
    BrightEmsSelectDescription(
        key="ac_charge_level",
        translation_key="ac_charge_level",
        register=REG_AC_CHARGE_LEVEL,
        options=LEVEL_OPTIONS,
        first_value=1,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        value_fn=lambda d: f"level_{d['ac_charge_level']}" if d.get("ac_charge_level") else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BrightEmsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(BrightEmsSelect(coordinator, d) for d in SELECTS)


class BrightEmsSelect(BrightEmsEntity, SelectEntity):
    entity_description: BrightEmsSelectDescription

    @property
    def current_option(self) -> str | None:
        value = self.value
        return value if value in self.entity_description.options else None

    async def async_select_option(self, option: str) -> None:
        index = self.entity_description.options.index(option)
        await async_write(
            self.coordinator, self.entity_description.register, index + self.entity_description.first_value
        )

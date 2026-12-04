"""Numbers: charge limits, MPPT current limit, AC charge delay."""

from __future__ import annotations

from dataclasses import dataclass
import math

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfElectricCurrent, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BrightEmsConfigEntry
from .const import REG_AC_CHARGE_DELAY, REG_CHARGE_LIMIT, REG_DC_INPUT_CURRENT, REG_DISCHARGE_LIMIT
from .entity import BrightEmsDescriptionMixin, BrightEmsEntity
from .write import async_write


@dataclass(frozen=True, kw_only=True)
class BrightEmsNumberDescription(BrightEmsDescriptionMixin, NumberEntityDescription):
    register: int
    scale: int = 1  # register counts per displayed unit


NUMBERS: tuple[BrightEmsNumberDescription, ...] = (
    # Holding 67: upper SOC for AC charging only; solar charging ignores it.
    BrightEmsNumberDescription(
        key="charge_limit",
        translation_key="charge_limit",
        register=REG_CHARGE_LIMIT,
        scale=10,
        native_min_value=60,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
    ),
    BrightEmsNumberDescription(
        key="discharge_limit",
        translation_key="discharge_limit",
        register=REG_DISCHARGE_LIMIT,
        scale=10,
        native_min_value=0,
        native_max_value=50,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
    ),
    # Holding 20: DC/PV charging current limit, 1 A steps, capped at the unit's own maximum (holding 17).
    BrightEmsNumberDescription(
        key="dc_input_current_limit",
        translation_key="dc_input_current_limit",
        register=REG_DC_INPUT_CURRENT,
        native_min_value=1,
        native_max_value=20,
        native_step=1,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=NumberDeviceClass.CURRENT,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.SLIDER,
    ),
    # Holding 63: AC charging stays off until this many minutes pass (counts down each minute).
    # Solar charging is not affected.
    BrightEmsNumberDescription(
        key="ac_charge_delay",
        translation_key="ac_charge_delay",
        register=REG_AC_CHARGE_DELAY,
        native_min_value=0,
        native_max_value=5000,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=NumberDeviceClass.DURATION,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.BOX,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BrightEmsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(BrightEmsNumber(coordinator, d) for d in NUMBERS)


class BrightEmsNumber(BrightEmsEntity, NumberEntity):
    entity_description: BrightEmsNumberDescription

    @property
    def native_value(self) -> float | None:
        return self.value

    @property
    def native_max_value(self) -> float:
        if self.entity_description.register == REG_DC_INPUT_CURRENT:
            unit_max = self.data.get("dc_input_max_current")
            if unit_max:
                return float(min(unit_max, 20))
        return self.entity_description.native_max_value

    async def async_set_native_value(self, value: float) -> None:
        if not math.isfinite(value):
            raise HomeAssistantError(f"{value} is not a number")
        raw = round(value * self.entity_description.scale)
        await async_write(self.coordinator, self.entity_description.register, raw)

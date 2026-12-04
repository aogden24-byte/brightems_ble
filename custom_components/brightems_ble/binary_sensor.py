"""Binary sensors: link, inputs present/charging, expansion packs, BMS state, faults."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BrightEmsConfigEntry
from .entity import BrightEmsDescriptionMixin, BrightEmsEntity


@dataclass(frozen=True, kw_only=True)
class BrightEmsBinaryDescription(BrightEmsDescriptionMixin, BinarySensorEntityDescription):
    """Binary sensor description."""


def _b(
    key: str, device_class: BinarySensorDeviceClass | None = None, *, enabled: bool = True, diagnostic: bool = False
) -> BrightEmsBinaryDescription:
    return BrightEmsBinaryDescription(
        key=key,
        translation_key=key,
        device_class=device_class,
        entity_registry_enabled_default=enabled,
        entity_category=EntityCategory.DIAGNOSTIC if diagnostic else None,
    )


BC = BinarySensorDeviceClass
BINARY_SENSORS: tuple[BrightEmsBinaryDescription, ...] = (
    _b("s1_connected", BC.CONNECTIVITY),
    _b("s2_connected", BC.CONNECTIVITY),
    _b("s3_connected", BC.CONNECTIVITY, enabled=False),
    _b("s4_connected", BC.CONNECTIVITY, enabled=False),
    _b("grid_present", BC.PLUG),
    _b("grid_charging", BC.BATTERY_CHARGING),
    _b("dc_input_present", BC.PLUG),
    _b("dc_charging", BC.BATTERY_CHARGING),
    _b("car_input_present", BC.PLUG, enabled=False),
    _b("car_charging", BC.BATTERY_CHARGING, enabled=False),
    _b("hv_pv_present", BC.PLUG, enabled=False),
    _b("hv_pv_charging", BC.BATTERY_CHARGING, enabled=False),
    _b("ac_inverter_output", BC.RUNNING),
    _b("eco_mode", enabled=False),
    _b("bms_charging", BC.BATTERY_CHARGING),
    _b("bms_discharging"),
    _b("bms_fully_charged"),
    _b("bms_balancing"),
    _b("fault", BC.PROBLEM),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BrightEmsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [BrightEmsBinarySensor(coordinator, d) for d in BINARY_SENSORS]
    entities.append(BrightEmsLinkSensor(coordinator))
    async_add_entities(entities)


class BrightEmsBinarySensor(BrightEmsEntity, BinarySensorEntity):
    entity_description: BrightEmsBinaryDescription

    @property
    def is_on(self) -> bool | None:
        value = self.value
        return None if value is None else bool(value)


class BrightEmsLinkSensor(BrightEmsEntity, BinarySensorEntity):
    """Bluetooth link to the station; always available so it can show 'disconnected'."""

    def __init__(self, coordinator, description=None) -> None:
        super().__init__(
            coordinator,
            BinarySensorEntityDescription(
                key="connected",
                translation_key="connected",
                device_class=BC.CONNECTIVITY,
                entity_category=EntityCategory.DIAGNOSTIC,
            ),
        )

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.link.connected and self.coordinator.fresh

    @property
    def extra_state_attributes(self):
        link = self.coordinator.link
        return {
            "via": link.via,
            "rssi": link.rssi,
            "mtu": link.mtu,
            "service": link.layout[0] if link.layout else None,
            "last_error": link.last_error,
        }

"""Base entity: one device per power station."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import BrightEmsCoordinator


@dataclass(frozen=True, kw_only=True)
class BrightEmsDescriptionMixin:
    """Common description fields."""

    value_fn: Callable[[dict[str, Any]], Any] | None = None
    available_fn: Callable[[dict[str, Any]], bool] | None = None


class BrightEmsEntity(CoordinatorEntity[BrightEmsCoordinator]):
    _attr_has_entity_name = True
    entity_description: EntityDescription

    def __init__(self, coordinator: BrightEmsCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.address}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            name=coordinator.config_entry.title,
            manufacturer=MANUFACTURER,
        )

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def value(self) -> Any:
        fn = getattr(self.entity_description, "value_fn", None)
        return fn(self.data) if fn else self.data.get(self.entity_description.key)

    @property
    def available(self) -> bool:
        if not self.coordinator.fresh:
            return False
        fn = getattr(self.entity_description, "available_fn", None)
        if fn is not None and not fn(self.data):
            return False
        return self.value is not None

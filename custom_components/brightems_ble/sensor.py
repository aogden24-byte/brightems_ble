"""Sensors: power flows, battery, AC, ports, settings and identity."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BrightEmsConfigEntry
from .entity import BrightEmsDescriptionMixin, BrightEmsEntity


@dataclass(frozen=True, kw_only=True)
class BrightEmsSensorDescription(BrightEmsDescriptionMixin, SensorEntityDescription):
    """Sensor description."""


DIAG = EntityCategory.DIAGNOSTIC


def _power(
    key: str, *, enabled: bool = True, category: EntityCategory | None = None, **kw
) -> BrightEmsSensorDescription:
    return BrightEmsSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        entity_registry_enabled_default=enabled,
        entity_category=category,
        **kw,
    )


def _port(key: str, *, enabled: bool = True) -> BrightEmsSensorDescription:
    return BrightEmsSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_registry_enabled_default=enabled,
    )


def _soc(key: str, pack: str | None = None, *, enabled: bool = True) -> BrightEmsSensorDescription:
    return BrightEmsSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_registry_enabled_default=enabled,
        available_fn=(lambda d, pack=pack: bool(d.get(f"{pack}_connected"))) if pack else None,
    )


def _minutes(key: str, *, enabled: bool = True) -> BrightEmsSensorDescription:
    return BrightEmsSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        entity_registry_enabled_default=enabled,
    )


def _diag(
    key: str,
    *,
    unit: str | None = None,
    device_class: SensorDeviceClass | None = None,
    enabled: bool = True,
    precision: int | None = None,
) -> BrightEmsSensorDescription:
    return BrightEmsSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=unit,
        device_class=device_class,
        entity_category=DIAG,
        entity_registry_enabled_default=enabled,
        suggested_display_precision=precision,
    )


SENSORS: tuple[BrightEmsSensorDescription, ...] = (
    # Battery
    _soc("soc"),
    _soc("s1_soc", "s1"),
    _soc("s2_soc", "s2"),
    _soc("s3_soc", "s3", enabled=False),
    _soc("s4_soc", "s4", enabled=False),
    _minutes("time_to_full"),
    _minutes("time_to_empty"),
    # Inputs, reported by the station
    _power("ac_input_power"),
    _power("dc_input_power"),
    _power("usbc_input_power", enabled=False),
    _power("total_input_power"),
    # Outputs, reported by the station
    _power("ac_output_power"),
    _power("total_output_power"),
    _power("light_power", enabled=False),
    # Derived flows: bypass, expansion packs and the main battery, each one way and net
    _power("ac_bypass_power"),
    _power("ac_inverter_power"),
    _power("dc_port_output_power"),
    _power("main_battery_charge_power"),
    _power("main_battery_discharge_power"),
    _power("main_battery_net_power"),
    _power("expansion_charge_power"),
    _power("expansion_discharge_power"),
    _power("expansion_net_power"),
    _power("battery_charge_power"),
    _power("battery_discharge_power"),
    _power("battery_net_power"),
    # DC and USB ports (0.1 W resolution)
    _port("usb_a1_power"),
    _port("usb_a2_power"),
    _port("usb_a3_power", enabled=False),
    _port("usb_c1_power"),
    _port("usb_c2_power"),
    _port("usb_c3_power"),
    _port("usb_c4_power"),
    _port("usb_c5_power", enabled=False),
    _port("usb1_power", enabled=False),
    _port("usb2_power", enabled=False),
    _port("usb3_power", enabled=False),
    _port("car_port_power"),
    _port("dc5521_power"),
    _port("xt60_power", enabled=False),
    _port("wireless_power", enabled=False),
    # AC
    BrightEmsSensorDescription(
        key="ac_output_voltage",
        translation_key="ac_output_voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        # The idle inverter leaves a residual reading while the AC output is off.
        available_fn=lambda d: bool(d.get("ac_output")),
    ),
    BrightEmsSensorDescription(
        key="ac_output_frequency",
        translation_key="ac_output_frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        # The idle inverter leaves a residual reading while the AC output is off.
        available_fn=lambda d: bool(d.get("ac_output")),
    ),
    BrightEmsSensorDescription(
        key="grid_voltage",
        translation_key="grid_voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        available_fn=lambda d: bool(d.get("grid_present")),
    ),
    BrightEmsSensorDescription(
        key="grid_frequency",
        translation_key="grid_frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        available_fn=lambda d: bool(d.get("grid_present")),
    ),
    BrightEmsSensorDescription(
        key="ac_charge_level_watts",
        translation_key="ac_charge_level_watts",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
    ),
    _minutes("ac_charge_delay_remaining"),
    BrightEmsSensorDescription(
        key="pv_energy_total",
        translation_key="pv_energy_total",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1,
        # Input 60 reads 0 on the AFERIY P310 and FOSSiBOT F3600 Pro.
        entity_registry_enabled_default=False,
    ),
    BrightEmsSensorDescription(
        key="active_faults",
        translation_key="active_faults",
        value_fn=lambda d: (", ".join(d["faults"])[:255] or "none") if "faults" in d else None,
    ),
    # Diagnostics
    _diag("usable_capacity", unit="Ah", precision=1),
    _diag("rated_capacity_wh", unit=UnitOfEnergy.WATT_HOUR, device_class=SensorDeviceClass.ENERGY_STORAGE),
    _diag("rated_capacity_ah", unit="Ah"),
    _diag("battery_chemistry"),
    _diag("cells_series"),
    _diag("cells_parallel"),
    _diag("ac_charge_max_power", unit=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER),
    _diag("ac_charge_level_setting_watts", unit=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER),
    _diag("dc_input_max_power", unit=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER),
    _diag("dc_input_max_current", unit=UnitOfElectricCurrent.AMPERE, device_class=SensorDeviceClass.CURRENT),
    _diag("dc_input_min_voltage", unit=UnitOfElectricPotential.VOLT, device_class=SensorDeviceClass.VOLTAGE),
    _diag("dc_input_max_voltage", unit=UnitOfElectricPotential.VOLT, device_class=SensorDeviceClass.VOLTAGE),
    _diag("ac_input_state_code"),
    _diag("protocol_version"),
    _diag("hardware_id"),
    _diag("system_state", enabled=False),
    _diag("bms_status", enabled=False),
    _diag("shutdown_wait_time", unit=UnitOfTime.MINUTES, enabled=False),
    _diag("inverter_output_power", unit=UnitOfPower.WATT, device_class=SensorDeviceClass.POWER, enabled=False),
    _diag("inverter_apparent_power", unit="VA", device_class=SensorDeviceClass.APPARENT_POWER, enabled=False),
    _diag(
        "ble_rssi",
        unit=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        enabled=False,
    ),
    _diag("ble_via"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BrightEmsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(BrightEmsSensor(coordinator, description) for description in SENSORS)


class BrightEmsSensor(BrightEmsEntity, SensorEntity):
    entity_description: BrightEmsSensorDescription

    @property
    def native_value(self):
        return self.value

    @property
    def extra_state_attributes(self):
        if self.entity_description.key == "active_faults":
            return {"faults": self.data.get("faults", [])}
        return None

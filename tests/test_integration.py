"""Home Assistant tests: setup, entity states, writes and the config flow.

The Bluetooth link is replaced by a fake that feeds register dumps captured
from an AFERIY P310, so these run without hardware.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

from custom_components.brightems_ble import protocol as p
from custom_components.brightems_ble.ble import BrightEmsLink
from custom_components.brightems_ble.const import DOMAIN

from .test_protocol import AFERIY_HOLDING, AFERIY_INPUT

ADDRESS = "DC:1E:D5:E4:5D:D6"


def _fake_start(self: BrightEmsLink) -> None:
    self.connected = True
    self.via = "test proxy"
    self.input_regs, self.input_time = list(AFERIY_INPUT), time.monotonic()
    self.holding_regs, self.holding_time = list(AFERIY_HOLDING), time.monotonic()
    self._on_data()


async def _fake_stop(self: BrightEmsLink) -> None:
    self.connected = False


@pytest.fixture
async def entry(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="Aferiy", data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    with patch.object(BrightEmsLink, "start", _fake_start), patch.object(BrightEmsLink, "stop", _fake_stop):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry
        await hass.config_entries.async_unload(entry.entry_id)


def _enable(hass: HomeAssistant, *entity_ids: str) -> None:
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    for entity_id in entity_ids:
        registry.async_update_entity(entity_id, disabled_by=None)


async def test_states(hass: HomeAssistant, entry) -> None:
    def state(entity_id: str) -> str:
        st = hass.states.get(entity_id)
        assert st is not None, entity_id
        return st.state

    assert state("sensor.aferiy_battery") == "71.0"
    assert state("sensor.aferiy_expansion_1_battery") == "66.6"
    assert state("sensor.aferiy_expansion_2_battery") == "unavailable"
    assert state("sensor.aferiy_ac_bypass_power") == "1053.0"
    assert state("sensor.aferiy_expansions_net_power") == "112.0"
    assert state("sensor.aferiy_all_batteries_charge_power") == "160.0"
    assert state("sensor.aferiy_solar_dc_input_power") == "160"
    assert state("sensor.aferiy_grid_voltage") == "119.3"
    assert state("sensor.aferiy_ac_charge_level") == "300"
    assert state("sensor.aferiy_active_faults") == "none"
    assert state("binary_sensor.aferiy_grid_input") == "on"
    assert state("binary_sensor.aferiy_expansion_1") == "on"
    assert state("binary_sensor.aferiy_bluetooth_connection") == "on"
    assert state("switch.aferiy_ac_output") == "on"
    assert state("switch.aferiy_usb_output") == "off"
    assert state("switch.aferiy_dc_source_mode_mppt_off") == "off"
    assert state("number.aferiy_ac_charge_limit") == "100.0"
    assert state("number.aferiy_solar_dc_current_limit") == "20"
    assert state("number.aferiy_ac_charge_delay") == "482"
    assert state("select.aferiy_light") == "off"

    from homeassistant.helpers import device_registry as dr

    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, ADDRESS)})
    assert device.model == "3840 Wh, 1500 W AC charging"
    assert device.hw_version == "0x0600"


async def test_writes_go_through_the_allowlist(hass: HomeAssistant, entry) -> None:
    sent: list[bytes] = []

    async def fake_exchange(self, frame: bytes, function: int, matches):
        sent.append(frame)
        reply = p.parse_frame(frame) if function == p.FC_WRITE else p.Frame(function=function, raw=b"")
        assert function != p.FC_WRITE or matches(reply)
        return reply

    with patch.object(BrightEmsLink, "_exchange", fake_exchange), patch("asyncio.sleep"):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.aferiy_ac_charge_limit", "value": 90}, blocking=True
        )
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.aferiy_ac_output"}, blocking=True)
        await hass.services.async_call(
            "select", "select_option", {"entity_id": "select.aferiy_light", "option": "sos"}, blocking=True
        )
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.aferiy_solar_dc_current_limit", "value": 11}, blocking=True
        )
    writes = [(f[2] << 8 | f[3], f[4] << 8 | f[5]) for f in sent if f[1] == p.FC_WRITE]
    assert writes == [(67, 900), (26, 0), (27, 2), (20, 11)]


async def test_write_blocked_without_unit_limits(hass: HomeAssistant, entry) -> None:
    entry.runtime_data.link.holding_regs = None
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.aferiy_solar_dc_current_limit", "value": 10}, blocking=True
        )


async def test_write_when_disconnected(hass: HomeAssistant, entry) -> None:
    entry.runtime_data.link.connected = False
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.aferiy_usb_output"}, blocking=True)


async def test_unavailable_when_stale(hass: HomeAssistant, entry) -> None:
    entry.runtime_data.link.input_time = time.monotonic() - 3600
    entry.runtime_data.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.aferiy_battery").state == "unavailable"
    assert hass.states.get("binary_sensor.aferiy_bluetooth_connection").state == "off"


async def test_diagnostics(hass: HomeAssistant, entry) -> None:
    from custom_components.brightems_ble.diagnostics import async_get_config_entry_diagnostics

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["input_registers"][56] == 710
    assert len(diag["holding_registers"]) == 72
    assert "serial_number" not in diag["decoded"]


# --------------------------------------------------------------------------- config flow


async def test_manual_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
    assert result["step_id"] == "manual"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: "nope"})
    assert result["errors"] == {CONF_ADDRESS: "invalid_mac"}
    with patch("custom_components.brightems_ble.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: "dc-1e-d5-e4-5d-d6", "name": "Aferiy"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Aferiy" and result["data"] == {CONF_ADDRESS: ADDRESS}


def _service_info(name: str = "POWER-5DD6") -> BluetoothServiceInfoBleak:
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData

    adv = AdvertisementData(
        local_name=name,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        tx_power=None,
        rssi=-60,
        platform_data=(),
    )
    return BluetoothServiceInfoBleak(
        name=name,
        address=ADDRESS,
        rssi=-60,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        source="local",
        device=BLEDevice(ADDRESS, name, None),
        advertisement=adv,
        connectable=True,
        time=time.monotonic(),
        tx_power=None,
    )


async def test_bluetooth_discovery(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=_service_info()
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "bluetooth_confirm"
    with patch("custom_components.brightems_ble.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Fossi"})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["title"] == "Fossi"

    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=_service_info()
    )
    assert again["type"] is FlowResultType.ABORT and again["reason"] == "already_configured"


async def test_options_flow(hass: HomeAssistant, entry) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    with patch.object(BrightEmsLink, "start", _fake_start), patch.object(BrightEmsLink, "stop", _fake_stop):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"connection": "auto", "scan_interval": 3, "settings_interval": 60}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"connection": "auto", "scan_interval": 3, "settings_interval": 60}


async def test_nan_number_rejected(hass: HomeAssistant, entry) -> None:
    with pytest.raises((HomeAssistantError, ValueError)):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.aferiy_ac_charge_limit", "value": "nan"}, blocking=True
        )


async def test_generic_power_name_must_be_four_hex(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=_service_info("POWER-BANK-XL")
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_supported"


async def test_ac_readings_only_while_ac_output_on(hass: HomeAssistant, entry) -> None:
    assert hass.states.get("sensor.aferiy_ac_output_voltage").state == "119.2"
    link = entry.runtime_data.link
    link.input_regs[41] &= ~(1 << 11)  # system state bit 27: AC output off
    link.input_regs[18] = 12  # residual reading from the idle inverter
    link._on_data()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.aferiy_ac_output_voltage").state == "unavailable"
    assert hass.states.get("sensor.aferiy_ac_output_frequency").state == "unavailable"


async def test_solar_energy_total_disabled_by_default(hass: HomeAssistant, entry) -> None:
    from homeassistant.helpers import entity_registry as er

    assert er.async_get(hass).async_get("sensor.aferiy_solar_energy_total").disabled_by is not None

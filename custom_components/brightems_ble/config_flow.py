"""Config flow: Bluetooth discovery, pick from nearby stations, or enter the MAC address."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .ble import scanners_seeing
from .const import (
    CONF_CONNECTION,
    CONF_SCAN_INTERVAL,
    CONF_SETTINGS_INTERVAL,
    CONNECTION_AUTO,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SETTINGS_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .protocol import NAME_PREFIXES

MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
MANUAL = "manual"


POWER_NAME_RE = re.compile(r"^POWER-[0-9A-F]{4}$")


def looks_like_station(info: BluetoothServiceInfoBleak) -> bool:
    """Brand prefixes, or the generic POWER-XXXX name (exactly four hex digits)."""
    name = (info.name or "").upper()
    if name.startswith("POWER-"):
        return bool(POWER_NAME_RE.match(name))
    return name.startswith(NAME_PREFIXES)


def default_title(name: str | None, address: str) -> str:
    if name and name.upper() != address.replace(":", "-").upper():
        return name
    return f"Power station {address[-5:].replace(':', '')}"


class BrightEmsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict[str, str] = {}  # address -> label
        self._discovery: BluetoothServiceInfoBleak | None = None

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()
        if not looks_like_station(discovery_info):
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": default_title(discovery_info.name, discovery_info.address)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._discovery is not None
        title = default_title(self._discovery.name, self._discovery.address)
        if user_input is not None:
            return self.async_create_entry(
                title=user_input.get(CONF_NAME) or title, data={CONF_ADDRESS: self._discovery.address.upper()}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_NAME, default=title): str}),
            description_placeholders={"name": self._discovery.name or "", "address": self._discovery.address},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == MANUAL:
                return await self.async_step_manual()
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            name = self._discovered.get(address, "").split(" (")[0]
            return self.async_create_entry(title=default_title(name, address), data={CONF_ADDRESS: address})

        configured = self._async_current_ids(include_ignore=False)
        self._discovered = {}
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            address = info.address.upper()
            if address in configured or not looks_like_station(info):
                continue
            self._discovered[address] = f"{info.name} ({address}, {info.rssi} dBm)"
        options = [{"value": a, "label": label} for a, label in self._discovered.items()]
        options.append({"value": MANUAL, "label": "Enter the Bluetooth MAC address"})
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={"count": str(len(self._discovered))},
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper().replace("-", ":")
            if not MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_mac"
            else:
                await self.async_set_unique_id(address, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
                title = user_input.get(CONF_NAME) or default_title(info.name if info else None, address)
                return self.async_create_entry(title=title, data={CONF_ADDRESS: address})
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): str, vol.Optional(CONF_NAME): str}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BrightEmsOptionsFlow()


class BrightEmsOptionsFlow(OptionsFlow):
    """Which adapter/proxy to connect through, and how often to poll."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_CONNECTION: user_input[CONF_CONNECTION],
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_SETTINGS_INTERVAL: int(user_input[CONF_SETTINGS_INTERVAL]),
                }
            )
        opts = self.config_entry.options
        current = opts.get(CONF_CONNECTION, CONNECTION_AUTO)
        choices = [{"value": CONNECTION_AUTO, "label": "Automatic (best signal, fails over)"}]
        for source, name, rssi in scanners_seeing(self.hass, self.config_entry.unique_id):
            choices.append({"value": source, "label": f"Only via {name} ({rssi} dBm)"})
        if current not in [c["value"] for c in choices]:
            choices.append({"value": current, "label": f"Only via {current} (not in range now)"})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONNECTION, default=current): SelectSelector(
                        SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=1,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_SETTINGS_INTERVAL, default=opts.get(CONF_SETTINGS_INTERVAL, DEFAULT_SETTINGS_INTERVAL)
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=10, max=600, step=5, unit_of_measurement="s", mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
        )

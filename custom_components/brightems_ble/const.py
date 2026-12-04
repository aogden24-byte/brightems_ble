"""Constants for the BrightEMS Bluetooth integration."""

from __future__ import annotations

DOMAIN = "brightems_ble"
MANUFACTURER = "BrightEMS (Sydpower)"

CONF_CONNECTION = "connection"  # "auto" or the source of one Bluetooth adapter/proxy
CONF_SCAN_INTERVAL = "scan_interval"  # live data, seconds
CONF_SETTINGS_INTERVAL = "settings_interval"  # settings and identity, seconds

CONNECTION_AUTO = "auto"
DEFAULT_SCAN_INTERVAL = 5
DEFAULT_SETTINGS_INTERVAL = 30
MIN_SCAN_INTERVAL = 2
MAX_SCAN_INTERVAL = 60

# Holding registers the controls write. The safety allowlist lives in protocol.py.
REG_AC_CHARGE_LEVEL = 13
REG_DC_INPUT_TYPE = 15
REG_DC_INPUT_CURRENT = 20
REG_USB = 24
REG_DC = 25
REG_AC = 26
REG_LIGHT = 27
REG_KEY_SOUND = 56
REG_AC_SILENT = 57
REG_AC_CHARGE_DELAY = 63
REG_DISCHARGE_LIMIT = 66
REG_CHARGE_LIMIT = 67

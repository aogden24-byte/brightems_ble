# Changelog

## 0.1.2

- New brand icon: an illustrated power station in three-quarter view.

## 0.1.1

- AC output voltage and frequency are unavailable while the AC output is off, instead of showing the idle inverter's residual reading.
- Solar energy total is disabled by default; input 60 reads 0 on the AFERIY P310 and FOSSiBOT F3600 Pro.

## 0.1.0

First release.

- Bluetooth connection through a local adapter or ESPHome proxy, with an option to pin one proxy.
- Live data and settings from the Sydpower V0 register map.
- Derived flows: AC bypass, AC inverter, expansion packs, main battery and all batteries, each one way and net.
- Controls: outputs, light, AC and discharge limits, solar current limit, DC source mode, AC charge delay, silent charging, key sound.
- Write allowlist; holding 68 is never written.
- Diagnostics download with raw registers for reporting new models.

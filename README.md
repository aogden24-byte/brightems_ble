# BrightEMS power stations over Bluetooth: FOSSiBOT, AFERIY, ABOK, SYDPOWER

Local Home Assistant control and monitoring for portable power stations that use the **BrightEMS** app, including **FOSSiBOT**, **AFERIY**, **ABOK** and other units built by **SYDPOWER**. It talks to the station directly over Bluetooth, through your Home Assistant Bluetooth adapter or any **ESPHome Bluetooth proxy**. No cloud, no Wi-Fi pairing, no dedicated ESP32 per station.

If you use [ESP-FBot](https://github.com/Ylianst/ESP-FBot) today, this does the same job without the extra ESP32, and adds the power flows the station does not report on its own.

## What you get

- **Battery:** main SOC, up to four expansion packs (SOC and connected), time to full, time to empty.
- **Power reported by the station:** AC charging, solar (DC) input, USB-C input, total input, AC output, total output, every USB-A/USB-C/car/DC port.
- **Power the station does not report, worked out from its totals:**
  - **AC bypass** (grid passed straight through to the outlets) and **AC inverter** power, kept apart.
  - **Expansion packs:** charge, discharge and net power, summed over all connected packs.
  - **Main battery:** charge, discharge and net power.
  - **All batteries:** charge, discharge and net power.
  - **DC and USB output:** all ports combined.

  Each flow is available one way (charge or discharge, never negative) and as a net value.
- **AC:** output voltage and frequency, grid voltage and frequency, AC charge level in watts (correct for both the 1100 W and 1500 W classes).
- **State:** grid, solar, car and high-voltage solar present and charging; inverter running; BMS charging, discharging, full and balancing; a fault flag with the active fault names.
- **Controls:** AC, DC and USB outputs; light mode; AC charge limit; discharge limit; solar (DC) current limit; **DC source mode** (stops MPPT sweeping); AC charge delay; silent AC charging; key sound.
- **Identity:** rated capacity, chemistry, cell layout, DC input limits, firmware versions, hardware ID.

## Bluetooth or MQTT?

If Bluetooth cannot reach your station, [iamslan/ha-fossibot](https://github.com/iamslan/ha-fossibot) is the alternative. It reads the same stations over Wi-Fi through the BrightEMS cloud and MQTT, and its register map is the one this integration decodes.

This integration uses Bluetooth because:

- **It is faster.** Live data arrives every 5 s by default. Over Wi-Fi, stations can take several seconds to answer each read.
- **It holds a connection.** The Wi-Fi modules in these stations drop off the network regularly. A Bluetooth link from a nearby proxy reconnects on its own.
- **It needs no cloud.** Nothing has to be set up in the BrightEMS app, so it also works during an internet outage.

Do not run both against the same station at the same time if you use the controls. Each sees the other's changes only on its next read.

## Supported stations

Any station that works with the BrightEMS app over Bluetooth and uses the Sydpower "V0" register map should work. Stations usually advertise as `POWER-XXXX`.

| Station | Status |
|---|---|
| AFERIY P310 | Tested |
| FOSSiBOT F3600 Pro | Tested |
| AFERIY P210, P280 | Same platform, expected to work |
| FOSSiBOT F2400 | Same platform, expected to work |
| ABOK Ark3600 | Same platform, expected to work |
| SYDPOWER N052, N066 | Same platform, expected to work |
| VEVOR, Indien, SolarPlay stations built by SYDPOWER | Reported to share the platform, untested |
| FOSSiBOT F1800 (`FOSS_…`, service FFFF) | Different Bluetooth layout, tried automatically, untested |
| Newer "protocol V1" models (FOSSiBOT F7200, balcony storage) | Different register map, not supported yet |
| AFERIY PS240 (service 00FF) | Different protocol, not supported |

If yours is not listed, try it and open an issue with the **diagnostics** download (device page › ⋮ › Download diagnostics). It contains the raw registers, which is all that is needed to add a model.

## Requirements

- Home Assistant 2024.12 or newer with the Bluetooth integration.
- A local Bluetooth adapter, or an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) within range with `active: true`.
- The station accepts **one Bluetooth connection at a time.** Close the BrightEMS app, and power off or remove any ESP-FBot ESP32 connected to the same station, before adding it.

## Install

**HACS:** HACS › ⋮ › Custom repositories › add this repository as an **Integration** › install **BrightEMS Power Stations** › restart Home Assistant.

**Manual:** copy `custom_components/brightems_ble` into `/config/custom_components/` and restart.

## Set up

Stations in range are discovered automatically (Settings › Devices & services). You can also add one with **Add integration › BrightEMS Power Stations**, pick it from the list, or enter its Bluetooth MAC address.

**Options** (Configure on the integration):
- **Connect through:** automatic (best signal, fails over), or one specific adapter/proxy. Pinning helps keep the connection off a proxy that already holds other active connections; ESPHome proxies hold about three each.
- **Live data interval:** default 5 s.
- **Settings interval:** default 30 s. Settings are also re-read right after every change.

## Safety

The station's firmware does not check values written to it, and writing 0 to its auto-shutdown register (holding 68) has permanently bricked units. This integration can write only these registers, and only within these ranges. Anything else is refused before it leaves Home Assistant.

| Register | Control | Allowed |
|---|---|---|
| 13 | AC charge level | 1-5 |
| 15 | DC input type | 0 (MPPT), 1 (DC source) |
| 20 | Solar (DC) current limit | 1 A up to the station's own maximum (holding 17), never above 20 A, and only after that maximum has been read |
| 24, 25, 26 | USB, DC, AC outputs | 0/1 |
| 27 | Light | 0-3 |
| 56, 57 | Key sound, silent AC charging | 0/1 |
| 63 | AC charge delay | 0-5000 min |
| 66 | Discharge limit | 0-50 % |
| 67 | AC charge limit | 60-100 % |

Holding 68 (auto shutdown), 17 (DC maximum current), 0 (factory reset) and 64 (power off) are never written.

## Notes on specific controls

- **AC charge limit** (holding 67) applies to AC charging only. Solar keeps charging to 100 %.
- **AC charge delay** (holding 63) keeps AC charging off for that many minutes, counting down by one each minute, then allows it. Solar charging is not affected. It is a simple way to hold a station in pass-through (bypass) mode.
- **AC charge level select** is disabled by default. On stations with a physical charge-level knob (AFERIY P310, FOSSiBOT F3600 Pro) the knob overrides it within about a second. The **AC charge level** sensor always shows the active level in watts.
- **Grid voltage** is unavailable without AC input. In that state the station reports a small code instead, shown as the **AC input state code** diagnostic (15 = cold-temperature charge protection).
- **Bypass** is only counted while the grid is present. These stations report inverter output (input 16) as 0, so with the grid present the AC output is pass-through, and without the grid it is all inverter.
- **Solar voltage and current** are not available. The station does not expose them over Bluetooth.
- **AC output voltage and frequency** are unavailable while the AC output is off. The idle inverter otherwise leaves a meaningless residual reading.
- **Solar energy total** (input 60) is disabled by default. It reads 0 on the AFERIY P310 and FOSSiBOT F3600 Pro; enable it if your model reports it.

## How the derived flows work

```
total input  (6)  = AC charging (3) + solar (4) + USB-C (5) + AC bypass + expansion discharge
total output (39) = AC output (20, includes bypass) + DC/USB ports + expansion charging
main battery net  = total input - total output
```

On an AFERIY P310 the expansion figure matched the expansion pack's SOC slope (38.4 Wh per %) within about 5 %, with and without bypass.

## Credits

- [Ylianst/ESP-FBot](https://github.com/Ylianst/ESP-FBot): Bluetooth service, framing and the original ESPHome component.
- [iamslan/ha-fossibot](https://github.com/iamslan/ha-fossibot): transcription of Sydpower's V0 Modbus register document.
- [dandwhelan/fossibot-bluetooth](https://github.com/dandwhelan/fossibot-bluetooth) and [schauveau/sydpower-mqtt](https://github.com/schauveau/sydpower-mqtt): protocol notes and the register 68 warning.

Not affiliated with SYDPOWER, BrightEMS, FOSSiBOT, AFERIY, ABOK, VEVOR, Indien or SolarPlay. Brand names are used only to describe compatibility.

## License

MIT

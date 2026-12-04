"""BrightEMS (Sydpower V0) Modbus-over-Bluetooth protocol.

Pure Python, no Home Assistant imports, so it can be unit tested on its own.

Framing (all big-endian, CRC-16/Modbus sent high byte first):

    request   11 03|04 00 00 00 50 CRC CRC          read 80 holding|input registers
    response  11 03|04 SS SS NN NN <2*NN data> CRC CRC   (header echoes start and count)
    write     11 06 RR RR VV VV CRC CRC              echoed back unchanged
    refused   11 83|84|86 EE CRC CRC                 Modbus exception

Register meanings follow Sydpower's "Inverter-Protocol-V0" document, as
transcribed by iamslan/ha-fossibot, cross-checked on an AFERIY P310 and a
FOSSiBOT F3600 Pro. Derived power flows (bypass, expansion packs, main
battery) were worked out and verified on the same units.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

ADDRESS = 0x11
FC_READ_HOLDING = 0x03
FC_READ_INPUT = 0x04
FC_WRITE = 0x06
REG_COUNT = 80
MAX_REGS = 125

# GATT layouts seen on BrightEMS hardware: (service, write characteristic, notify characteristic).
# The first is used by AFERIY P210/P310, FOSSiBOT F2400/F3600 Pro and the ABOK Ark line.
# The others were reported on newer or smaller models and are tried if the first is missing.
GATT_LAYOUTS: tuple[tuple[str, str, str], ...] = (
    (
        "0000a002-0000-1000-8000-00805f9b34fb",
        "0000c304-0000-1000-8000-00805f9b34fb",
        "0000c305-0000-1000-8000-00805f9b34fb",
    ),
    (
        "0000fff0-0000-1000-8000-00805f9b34fb",
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    (
        "0000ffff-0000-1000-8000-00805f9b34fb",
        "0000ff01-0000-1000-8000-00805f9b34fb",
        "0000ff02-0000-1000-8000-00805f9b34fb",
    ),
)

# Advertised names: "POWER-XXXX" (last 4 hex of an internal id) on most units.
# VEVOR is left out: it names many unrelated Bluetooth products; its stations advertise POWER-XXXX.
NAME_PREFIXES = ("POWER-", "FOSSIBOT", "AFERIY", "FOSS_", "ABOK", "INDIEN", "SOLARPLAY")


class ProtocolError(Exception):
    """Malformed frame or refused write."""


class WriteRefused(ProtocolError):
    """A write was blocked by the safety allowlist before it reached the station."""


# --------------------------------------------------------------------------- framing


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _with_crc(payload: bytes) -> bytes:
    crc = crc16(payload)
    return payload + bytes((crc >> 8, crc & 0xFF))


def build_read(function: int, start: int = 0, count: int = REG_COUNT) -> bytes:
    if function not in (FC_READ_HOLDING, FC_READ_INPUT):
        raise ValueError(f"not a read function: {function}")
    if not 0 < count <= MAX_REGS:
        raise ValueError(f"bad register count: {count}")
    return _with_crc(bytes((ADDRESS, function, start >> 8, start & 0xFF, count >> 8, count & 0xFF)))


def build_write_unchecked(register: int, value: int) -> bytes:
    """Raw write frame. Use build_write(), which applies the safety allowlist."""
    if not (0 <= register <= 0xFFFF and 0 <= value <= 0xFFFF):
        raise ValueError("register and value must be 16-bit")
    return _with_crc(bytes((ADDRESS, FC_WRITE, register >> 8, register & 0xFF, value >> 8, value & 0xFF)))


@dataclass
class Frame:
    function: int
    raw: bytes
    start: int | None = None
    registers: list[int] | None = None
    exception_code: int | None = None
    write_register: int | None = None
    write_value: int | None = None

    @property
    def is_exception(self) -> bool:
        return self.exception_code is not None


@dataclass
class FrameAssembler:
    """Reassembles notifications into frames.

    A 168-byte response arrives in one notification through an ESPHome proxy
    (MTU 517) but in several on a local adapter with a small MTU. Frames are
    delimited by their own header, checked by CRC, and a stale partial frame
    is dropped when it sits longer than ``stale_after`` seconds.
    """

    stale_after: float = 2.0
    buffer: bytearray = field(default_factory=bytearray)
    crc_errors: int = 0
    dropped_bytes: int = 0
    _last_feed: float = 0.0

    def reset(self) -> None:
        self.buffer.clear()

    def feed(self, data: bytes, now: float | None = None) -> list[Frame]:
        now = time.monotonic() if now is None else now
        if self.buffer and now - self._last_feed > self.stale_after:
            self.dropped_bytes += len(self.buffer)
            self.buffer.clear()
        self._last_feed = now
        self.buffer.extend(data)
        frames: list[Frame] = []
        while True:
            frame = self._take()
            if frame is None:
                return frames
            frames.append(frame)

    def _drop(self, n: int) -> None:
        del self.buffer[:n]
        self.dropped_bytes += n

    def _expected_length(self) -> int | None:
        """Total length of the frame at the head of the buffer, 0 for garbage, None if unknown yet."""
        buf = self.buffer
        if len(buf) < 2:
            return None
        function = buf[1]
        if function in (FC_READ_HOLDING, FC_READ_INPUT):
            if len(buf) < 6:
                return None
            start = (buf[2] << 8) | buf[3]
            count = (buf[4] << 8) | buf[5]
            # Only full reads of registers 0-79 are ever requested. Anything else is a
            # false header inside data, and waiting for it would stall the real frame.
            if start != 0 or count != REG_COUNT:
                return 0
            return 8 + 2 * count
        if function == FC_WRITE:
            return 8
        if function & 0x80:
            return 5
        return 0

    def _take(self) -> Frame | None:
        buf = self.buffer
        while True:
            while buf and buf[0] != ADDRESS:
                self._drop(1)
            total = self._expected_length()
            if total is None:
                return None
            if total == 0:
                self._drop(1)
                continue
            if len(buf) < total:
                return None
            raw = bytes(buf[:total])
            if crc16(raw[:-2]) != ((raw[-2] << 8) | raw[-1]):
                self.crc_errors += 1
                self._drop(1)
                continue
            del buf[:total]
            return parse_frame(raw)


def parse_frame(raw: bytes) -> Frame:
    function = raw[1]
    if function & 0x80:
        return Frame(function=function & 0x7F, raw=raw, exception_code=raw[2])
    if function == FC_WRITE:
        return Frame(
            function=function,
            raw=raw,
            write_register=(raw[2] << 8) | raw[3],
            write_value=(raw[4] << 8) | raw[5],
        )
    start = (raw[2] << 8) | raw[3]
    count = (raw[4] << 8) | raw[5]
    registers = [(raw[6 + 2 * i] << 8) | raw[7 + 2 * i] for i in range(count)]
    return Frame(function=function, raw=raw, start=start, registers=registers)


# --------------------------------------------------------------------------- decoding tables

# Combined 32-bit system state: input 41 (bits 31..16) and input 42 (bits 15..0).
SYSTEM_STATE_BITS: dict[str, int] = {
    "hv_pv_charging": 31,
    "hv_pv_present": 30,
    "car_charging": 29,
    "light_output": 28,
    "ac_output": 27,
    "dc_output": 26,
    "usb_output": 25,
    "car_input_present": 24,
    "dc_port_output": 23,
    "dc_charging": 22,
    "dc_input_present": 21,
    "grid_charging": 20,
    "grid_present": 19,
    "ac_inverter_output": 18,
    "grid_connected": 17,
    "wireless_charging": 16,
    "eco_mode": 12,
}

# Documented fault bits only. Bits the protocol marks "do not parse" carry
# normal state (MOSFETs, charging, balancing) and are left out on purpose.
FAULT_BITS: tuple[tuple[int, int, str], ...] = (
    (43, 15, "AC temperature fault"),
    (43, 14, "Battery voltage abnormal"),
    (43, 13, "AC system fault"),
    (43, 12, "Relay fault"),
    (43, 11, "Grid voltage abnormal (240 V)"),
    (43, 10, "Grid frequency abnormal (240 V)"),
    (43, 9, "Grid voltage abnormal (120 V)"),
    (43, 8, "Grid frequency abnormal (120 V)"),
    (43, 7, "UPS short circuit (A)"),
    (43, 6, "Off-grid overcurrent (A)"),
    (43, 5, "Off-grid voltage abnormal (A)"),
    (43, 4, "Overload level 3 (A)"),
    (43, 3, "Overload level 2 (A)"),
    (43, 2, "Overload level 1 (A)"),
    (43, 1, "BUS overvoltage"),
    (43, 0, "Output short circuit (A)"),
    (44, 8, "Current sensor fault"),
    (44, 6, "Off-grid overcurrent (B)"),
    (44, 5, "UPS short circuit (B)"),
    (44, 4, "Off-grid voltage abnormal (B)"),
    (44, 3, "Overload level 3 (B)"),
    (44, 2, "Overload level 2 (B)"),
    (44, 1, "Overload level 1 (B)"),
    (44, 0, "Output short circuit (B)"),
    (45, 5, "Battery overvoltage"),
    (45, 4, "DC 12 V channel 3 overcurrent"),
    (45, 3, "DC 12 V channel 1/2 overcurrent"),
    (45, 2, "DC input overcurrent"),
    (45, 1, "DC input overvoltage"),
    (45, 0, "PV board temperature abnormal"),
    (46, 3, "High-voltage PV overpower"),
    (46, 2, "High-voltage PV short circuit"),
    (46, 1, "High-voltage PV BUS overvoltage"),
    (46, 0, "High-voltage PV input overvoltage"),
    (47, 11, "AFE discharge over-temperature"),
    (47, 10, "AFE discharge under-temperature"),
    (47, 9, "AFE charge over-temperature"),
    (47, 8, "AFE charge under-temperature"),
    (47, 5, "AFE output short circuit"),
    (47, 4, "AFE charge overcurrent"),
    (47, 3, "AFE discharge overcurrent (level 2)"),
    (47, 2, "AFE discharge overcurrent (level 1)"),
    (47, 1, "AFE cell undervoltage"),
    (48, 5, "AFE fault"),
    (48, 4, "Battery MOSFET over-temperature"),
    (48, 3, "Battery charge under-temperature"),
    (48, 2, "Battery charge over-temperature"),
    (48, 1, "Battery discharge under-temperature"),
    (48, 0, "Battery discharge over-temperature"),
    (50, 5, "PD4 output overcurrent"),
    (50, 4, "PD3 output overcurrent"),
    (50, 2, "Wireless charging fault"),
    (50, 1, "PD2 output overcurrent"),
    (50, 0, "PD1 output overcurrent"),
    (51, 7, "Panel board temperature abnormal"),
    (51, 4, "DC 24 V output overcurrent"),
    (51, 3, "DC 12 V output overcurrent"),
    (51, 2, "QC2 output overcurrent"),
    (51, 1, "QC1 output overcurrent"),
    (51, 0, "USB1 output overcurrent"),
)

BMS_STATE_BITS: dict[str, int] = {  # input 48, informational
    "bms_charging": 15,
    "bms_discharging": 14,
    "bms_fully_discharged": 13,
    "bms_fully_charged": 12,
    "bms_balancing": 6,
}

LIGHT_MODES = {0: "off", 1: "on", 2: "sos", 3: "flash"}
BATTERY_CHEMISTRY = {1: "Ternary lithium", 2: "LiFePO4", 3: "Lead acid"}
NOMINAL_CELL_VOLTS = {1: 3.7, 2: 3.2, 3: 2.0}

# DC/USB output power registers in 0.1 W (input).
PORT_REGISTERS: dict[str, int] = {
    "xt60_power": 8,
    "car_port_power": 9,
    "dc5521_power": 10,
    "wireless_power": 13,
    "usb1_power": 26,
    "usb2_power": 27,
    "usb3_power": 28,
    "usb_a1_power": 30,
    "usb_a2_power": 31,
    "usb_a3_power": 32,
    "usb_c1_power": 34,
    "usb_c2_power": 35,
    "usb_c3_power": 36,
    "usb_c4_power": 37,
    "usb_c5_power": 38,
}
# Ports counted in the derived DC/USB total (the set verified on a P310).
_PORT_SUM_REGISTERS = (8, 9, 10, 26, 27, 28, 30, 31, 32, 34, 35, 36, 37, 38)

SLAVE_SOC_REGISTERS = {"s1": 53, "s2": 55, "s3": 66, "s4": 67}


def _bit(value: int, bit: int) -> bool:
    return bool((value >> bit) & 1)


def _frequency(raw: int) -> float | None:
    """0.1 Hz on most units, 0.01 Hz on some; mains is always near 50 or 60 Hz."""
    if raw == 0:
        return None
    return round(raw / 100, 2) if raw >= 1000 else round(raw / 10, 1)


def _slave_soc(raw: int) -> float | None:
    """Expansion pack SOC: 0 = no pack, otherwise SOC + 1 % in 0.1 % steps."""
    return None if raw <= 0 else round((raw - 10) / 10, 1)


def charge_level_watts(level: int | None, max_ac_charge: int | None) -> int | None:
    """AC charge level 1-5 in watts: evenly spaced from 300 W to the unit's maximum.

    3600 W class (max 1500 W): 300, 600, 900, 1200, 1500.
    2400 W class (max 1100 W): 300, 500, 700, 900, 1100.
    """
    if level is None or not 1 <= level <= 5:
        return None
    top = max_ac_charge if max_ac_charge and max_ac_charge > 300 else 1100
    return round(300 + (top - 300) * (level - 1) / 4)


# --------------------------------------------------------------------------- input registers


def decode_input(regs: list[int]) -> dict[str, Any]:
    """Live data from an input-register (function 04) read of registers 0-79."""
    if len(regs) < 72:
        raise ProtocolError(f"input block too short: {len(regs)}")
    r = regs
    out: dict[str, Any] = {
        "soc": round(r[56] / 10, 1),
        "ac_charge_level_active": r[2] or None,
        "ac_input_power": r[3],
        "dc_input_power": r[4],
        "usbc_input_power": r[5],
        "total_input_power": r[6],
        "light_power": r[15],
        "inverter_output_power": r[16],
        "inverter_apparent_power": r[17],
        "ac_output_voltage": round(r[18] / 10, 1),
        "ac_output_frequency": _frequency(r[19]),
        "ac_output_power": r[20],
        # Without AC input, input 21 carries a small state code instead of a voltage
        # (15 = cold-temperature charge protection).
        "grid_voltage": round(r[21] / 10, 1) if r[21] >= 500 else None,
        "ac_input_state_code": r[21] if r[21] < 500 else None,
        "grid_frequency": _frequency(r[22]),
        "light_mode": LIGHT_MODES.get(r[25] & 0xFF),
        "total_output_power": r[39],
        "usable_capacity": round(r[54] / 10, 1),
        "ac_charge_delay_remaining": r[57],
        "time_to_full": r[58],
        "time_to_empty": r[59],
        "pv_energy_total": round((r[60] - 1) / 10, 1) if r[60] else None,
        "system_state": (r[41] << 16) | r[42],
        "bms_status": r[48],
    }
    for key, reg in PORT_REGISTERS.items():
        out[key] = round(r[reg] / 10, 1)

    state = out["system_state"]
    for key, bit in SYSTEM_STATE_BITS.items():
        out[key] = _bit(state, bit)
    for key, bit in BMS_STATE_BITS.items():
        out[key] = _bit(r[48], bit)

    for key, reg in SLAVE_SOC_REGISTERS.items():
        soc = _slave_soc(r[reg])
        out[f"{key}_soc"] = soc
        out[f"{key}_connected"] = soc is not None

    faults = [name for reg, bit, name in FAULT_BITS if _bit(r[reg], bit)]
    out["faults"] = faults
    out["fault"] = bool(faults)
    out.update(derive_flows(r, any(out[f"{k}_connected"] for k in SLAVE_SOC_REGISTERS)))
    return out


def derive_flows(r: list[int], expansions_connected: bool) -> dict[str, float]:
    """Power flows the station does not report directly.

    Total input (6) = AC charge (3) + DC/PV (4) + USB-C (5) + AC bypass + expansion discharge.
    Total output (39) = AC output (20, includes bypass) + DC/USB ports + expansion charging.
    Bypass exists only while grid voltage is present (state bit 19); input 16
    (inverter output) reads 0 on these units, so with grid present the AC output
    is pass-through, and without grid it is all inverter.
    """
    ports = r[15] + sum(r[i] for i in _PORT_SUM_REGISTERS) / 10
    grid_present = _bit((r[41] << 16) | r[42], 19)
    bypass = max(0, r[20] - r[16]) if grid_present else 0
    if expansions_connected:
        other_in = r[6] - r[3] - r[4] - r[5]
        exp_dis = max(0.0, other_in - bypass)
        exp_chg_raw = r[39] - r[20] - ports
        exp_net = exp_chg_raw - exp_dis
    else:
        exp_net = 0.0
    main_net = r[6] - r[39]
    return {
        "dc_port_output_power": round(ports, 1),
        "ac_bypass_power": float(bypass),
        "ac_inverter_power": float(max(0, r[20] - bypass)),
        "main_battery_net_power": float(main_net),
        "main_battery_charge_power": float(max(0, main_net)),
        "main_battery_discharge_power": float(max(0, -main_net)),
        "expansion_net_power": round(exp_net, 1),
        "expansion_charge_power": round(max(0.0, exp_net), 1),
        "expansion_discharge_power": round(max(0.0, -exp_net), 1),
        "battery_net_power": round(main_net + exp_net, 1),
        "battery_charge_power": round(max(0.0, main_net + exp_net), 1),
        "battery_discharge_power": round(max(0.0, -(main_net + exp_net)), 1),
    }


# --------------------------------------------------------------------------- holding registers


def _version(raw: int) -> str | None:
    return None if raw == 0 else f"{(raw & 0xFF) / 10:.1f}"


def _serial(regs: list[int]) -> str | None:
    chars = []
    for reg in regs[72:80]:
        for byte in (reg >> 8, reg & 0xFF):
            if 0x20 <= byte <= 0x7E:
                chars.append(chr(byte))
            elif byte:
                return None
    text = "".join(chars).strip()
    return text or None


def decode_holding(regs: list[int]) -> dict[str, Any]:
    """Settings and identity from a holding-register (function 03) read of registers 0-79."""
    if len(regs) < 72:
        raise ProtocolError(f"holding block too short: {len(regs)}")
    h = regs
    chemistry_code = h[40] >> 8
    rated_ah = h[40] & 0xFF
    cells_series = h[41] >> 8
    cells_parallel = h[41] & 0xFF
    cell_v = NOMINAL_CELL_VOLTS.get(chemistry_code)
    capacity_wh = round(cells_series * cell_v * rated_ah) if cell_v and cells_series and rated_ah else None
    return {
        "protocol_version": h[5] & 0x0F,
        "hardware_id": f"0x{h[11]:04X}",
        "model_code": h[11] & 0xFF,
        "ac_charge_level": h[13] if 1 <= h[13] <= 5 else None,
        "ac_charge_max_power": h[14] or None,
        "dc_input_type": "dc_source" if (h[15] & 0xFF) == 1 else "mppt",
        "dc_input_max_power": h[16] or None,
        "dc_input_max_current": (h[17] & 0xFF) or None,
        "dc_input_min_voltage": round(h[18] / 10, 1) if h[18] else None,
        "dc_input_max_voltage": round(h[19] / 10, 1) if h[19] else None,
        "dc_input_current_limit": (h[20] & 0xFF) or None,
        "usb_switch": h[24] == 1,
        "dc_switch": h[25] == 1,
        "ac_switch": h[26] == 1,
        "light_setting": LIGHT_MODES.get(h[27]),
        "battery_chemistry": BATTERY_CHEMISTRY.get(chemistry_code),
        "rated_capacity_ah": rated_ah or None,
        "cells_series": cells_series or None,
        "cells_parallel": cells_parallel or None,
        "rated_capacity_wh": capacity_wh,
        "firmware_ac": _version(h[47]),
        "firmware_bms": _version(h[48]),
        "firmware_pv": _version(h[49]),
        "firmware_panel": _version(h[50]),
        "key_sound": (h[56] & 0xFF) == 1,
        "ac_silent_charging": (h[57] & 0xFF) == 1,
        "usb_standby_time": h[59],
        "ac_standby_time": h[60],
        "dc_standby_time": h[61],
        "screen_timeout": h[62],
        "ac_charge_delay": h[63],
        "discharge_limit": round(h[66] / 10, 1),
        "charge_limit": round(h[67] / 10, 1),
        "shutdown_wait_time": h[68],
        "serial_number": _serial(h) if len(h) >= 80 else None,
    }


# --------------------------------------------------------------------------- safe writes

# The firmware does not validate writes. Writing 0 to holding 68 has bricked
# units in the field, so only these registers can be written, and only with
# these values. Everything else is refused before it leaves Home Assistant.
WRITABLE: dict[int, str] = {
    13: "AC charge level (1-5)",
    15: "DC input type (0 MPPT, 1 DC source)",
    20: "DC input current limit (1 A to the unit's maximum, at most 20 A)",
    24: "USB output (0/1)",
    25: "DC output (0/1)",
    26: "AC output (0/1)",
    27: "Light (0 off, 1 on, 2 SOS, 3 flash)",
    56: "Key sound (0/1)",
    57: "AC silent charging (0/1)",
    63: "AC charge delay (0-5000 min)",
    66: "Discharge limit (0-50 %, in 0.1 %)",
    67: "AC charge limit (60-100 %, in 0.1 %)",
}


def check_write(register: int, value: int, holding: list[int] | None) -> None:
    """Raise WriteRefused unless (register, value) is on the allowlist."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise WriteRefused(f"value must be an integer, got {value!r}")
    ok: bool
    if register in (15, 24, 25, 26, 56, 57):
        ok = value in (0, 1)
    elif register == 27:
        ok = value in (0, 1, 2, 3)
    elif register == 13:
        ok = 1 <= value <= 5
    elif register == 20:
        if not holding or len(holding) <= 17 or not (holding[17] & 0xFF):
            raise WriteRefused("DC input current limit needs the unit's maximum (holding 17) read first")
        ok = 1 <= value <= min(holding[17] & 0xFF, 20)
    elif register == 63:
        ok = 0 <= value <= 5000
    elif register == 66:
        ok = 0 <= value <= 500
    elif register == 67:
        ok = 600 <= value <= 1000
    else:
        raise WriteRefused(f"holding register {register} is not writable from Home Assistant")
    if not ok:
        raise WriteRefused(f"value {value} is outside the safe range for {WRITABLE[register]}")


def build_write(register: int, value: int, holding: list[int] | None) -> bytes:
    check_write(register, value, holding)
    return build_write_unchecked(register, value)

"""Protocol tests against frames and register dumps captured from real units."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

import pytest

# Load protocol.py on its own: it has no Home Assistant imports.
_PATH = Path(__file__).parents[1] / "custom_components" / "brightems_ble" / "protocol.py"
_spec = importlib.util.spec_from_file_location("brightems_protocol", _PATH)
p = importlib.util.module_from_spec(_spec)
sys.modules["brightems_protocol"] = p
_spec.loader.exec_module(p)


def _hex(text: str) -> bytes:
    return bytes.fromhex(" ".join(text.split()))


# Published by Ylianst/ESP-FBot (internals/README.md): an AFERIY unit's settings and status replies.
ESPFBOT_HOLDING = _hex("""
11 03 00 00 00 50 00 00 00 00 00 FF FF FF 00 00 00 01 00 00 00 00 00 00 00 00 00 00 06 00 00 09
00 02 05 DC 00 00 07 D0 00 14 00 73 06 40 00 14 03 00 00 E9 00 00 00 00 00 00 00 00 00 00 00 00
00 00 01 19 01 0A 02 03 00 00 00 00 00 00 00 00 00 03 00 00 00 00 02 50 0F 04 00 00 00 00 00 00
00 00 00 00 00 26 00 18 00 1B 00 24 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 03 01 E0
01 E0 01 2C 00 00 00 00 00 00 00 00 03 E8 00 05 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 CD 09""")
ESPFBOT_INPUT = _hex("""
11 04 00 00 00 50 00 00 00 00 00 02 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 00 00 00 00 02 58 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 30 00 40 00 00 00 00 00 00 00 00 00 00 00 03 14 00 00 03 A5 00 00 00 00 AB F1 00 00
00 00 00 FF FF FF 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 98 33""")


def _regs(dump: str) -> list[int]:
    regs = [0] * 80
    for item in dump.split():
        reg, value = item[1:].split("=")
        regs[int(reg)] = int(value)
    return regs


def _frame(function: int, regs: list[int]) -> bytes:
    body = bytes((0x11, function, 0, 0, 0, len(regs)))
    for reg in regs:
        body += bytes((reg >> 8, reg & 0xFF))
    crc = p.crc16(body)
    return body + bytes((crc >> 8, crc & 0xFF))


# AFERIY P310 on grid bypass with one expansion pack, charging from PV (2026-10-13).
AFERIY_INPUT = _regs(
    "r2=1 r4=160 r6=1216 r18=1192 r19=600 r20=1053 r21=1193 r22=6000 r39=1168 r41=2158 "
    "r47=12288 r48=32768 r53=676 r54=786 r56=710 r57=481 r58=1199 r62=255 r63=65535"
)
AFERIY_HOLDING = _regs(
    "r2=255 r3=65535 r5=1 r11=1536 r12=9 r13=1 r14=1500 r16=2000 r17=20 r18=115 r19=1600 r20=20 "
    "r21=768 r22=233 r26=1 r30=281 r31=266 r32=515 r37=3 r40=592 r41=3844 r47=38 r48=24 r49=27 "
    "r50=36 r59=3 r60=480 r61=480 r62=300 r63=482 r66=200 r67=1000 r68=480"
)
# FOSSiBOT F3600 Pro on inverter (no grid), PV in, no expansion pack (2026-10-13).
FOSSI_INPUT = _regs(
    "r2=2 r4=1740 r6=1740 r18=1197 r19=600 r20=1174 r21=6 r31=6 r39=1174 r41=2788 r42=984 "
    "r47=12288 r48=32768 r52=180 r54=755 r56=779 r58=174 r62=255 r63=65535"
)


# --------------------------------------------------------------------------- framing


def test_crc_matches_published_frames():
    assert p.crc16(ESPFBOT_HOLDING[:-2]) == 0xCD09
    assert p.crc16(ESPFBOT_INPUT[:-2]) == 0x9833


def test_requests_match_the_app():
    assert p.build_read(p.FC_READ_HOLDING) == _hex("11 03 00 00 00 50 66 47")
    assert p.build_read(p.FC_READ_INPUT) == _hex("11 04 00 00 00 50 A6 F2")
    assert p.build_write(57, 1, None) == _hex("11 06 00 39 00 01 97 9A")


def test_assembler_whole_frame():
    frames = p.FrameAssembler().feed(ESPFBOT_HOLDING, now=0)
    assert len(frames) == 1
    f = frames[0]
    assert f.function == p.FC_READ_HOLDING and f.start == 0 and len(f.registers) == 80
    assert f.registers[14] == 1500 and f.registers[68] == 5


def test_assembler_small_mtu_chunks_and_back_to_back_frames():
    asm = p.FrameAssembler()
    data = ESPFBOT_INPUT + ESPFBOT_HOLDING
    frames = []
    for i in range(0, len(data), 20):
        frames += asm.feed(data[i : i + 20], now=i / 1000)
    assert [f.function for f in frames] == [4, 3]
    assert asm.crc_errors == 0 and not asm.buffer


def test_assembler_resyncs_after_garbage_and_corruption():
    asm = p.FrameAssembler()
    bad = bytearray(ESPFBOT_INPUT)
    bad[50] ^= 0xFF
    frames = asm.feed(b"\x00\x41T+" + bytes(bad) + ESPFBOT_HOLDING, now=0)
    assert [f.function for f in frames] == [3]
    assert asm.crc_errors >= 1


def test_assembler_drops_stale_partial():
    asm = p.FrameAssembler()
    assert asm.feed(ESPFBOT_INPUT[:60], now=0) == []
    frames = asm.feed(ESPFBOT_HOLDING, now=5)
    assert [f.function for f in frames] == [3]


def test_exception_and_write_echo():
    exc = bytes((0x11, 0x86, 0x02))
    crc = p.crc16(exc)
    frames = p.FrameAssembler().feed(exc + bytes((crc >> 8, crc & 0xFF)) + _hex("11 06 00 39 00 01 97 9A"), now=0)
    assert frames[0].is_exception and frames[0].function == 6 and frames[0].exception_code == 2
    assert frames[1].write_register == 57 and frames[1].write_value == 1


# --------------------------------------------------------------------------- decoding


def test_decode_espfbot_input():
    regs = p.FrameAssembler().feed(ESPFBOT_INPUT, now=0)[0].registers
    d = p.decode_input(regs)
    assert d["soc"] == 93.3
    assert d["ac_charge_level_active"] == 2
    assert d["usable_capacity"] == 78.8
    assert d["s1_connected"] is False and d["s1_soc"] is None
    assert d["bms_discharging"] is True and d["fault"] is False


def test_decode_aferiy_bypass_with_expansion():
    d = p.decode_input(AFERIY_INPUT)
    assert d["soc"] == 71.0
    assert d["s1_soc"] == 66.6 and d["s1_connected"] and not d["s2_connected"]
    assert d["grid_present"] and d["dc_charging"] and d["ac_output"] and not d["usb_output"]
    assert d["grid_voltage"] == 119.3 and d["grid_frequency"] == 60.0
    assert d["ac_output_voltage"] == 119.2 and d["ac_output_frequency"] == 60.0
    assert d["ac_bypass_power"] == 1053 and d["ac_inverter_power"] == 0
    assert d["expansion_net_power"] == 112  # 115 W into the pack, 3 W from it
    assert d["main_battery_net_power"] == 48
    assert d["battery_net_power"] == 160  # all PV goes to the batteries
    assert d["battery_charge_power"] == 160 and d["battery_discharge_power"] == 0
    assert d["ac_charge_delay_remaining"] == 481
    assert d["bms_charging"] and d["faults"] == []


def test_decode_fossi_inverter_no_grid():
    d = p.decode_input(FOSSI_INPUT)
    assert not d["grid_present"]
    assert d["ac_bypass_power"] == 0  # the false-bypass bug: no grid, no bypass
    assert d["ac_inverter_power"] == 1174
    assert d["grid_voltage"] is None and d["ac_input_state_code"] == 6
    assert d["usb_a2_power"] == 0.6 and d["dc_port_output_power"] == 0.6
    assert d["expansion_net_power"] == 0 and d["main_battery_net_power"] == 566
    assert d["usb_output"] and d["dc_port_output"] and d["ac_output"]


def test_decode_holding_aferiy():
    h = p.decode_holding(AFERIY_HOLDING)
    assert h["hardware_id"] == "0x0600" and h["protocol_version"] == 1
    assert h["ac_charge_level"] == 1 and h["ac_charge_max_power"] == 1500
    assert h["dc_input_type"] == "mppt" and h["dc_input_max_current"] == 20
    assert h["dc_input_min_voltage"] == 11.5 and h["dc_input_max_voltage"] == 160.0
    assert h["battery_chemistry"] == "LiFePO4" and h["rated_capacity_ah"] == 80
    assert (h["cells_series"], h["cells_parallel"]) == (15, 4)
    assert h["rated_capacity_wh"] == 3840
    assert h["firmware_ac"] == "3.8" and h["firmware_bms"] == "2.4"
    assert h["charge_limit"] == 100.0 and h["discharge_limit"] == 20.0
    assert h["ac_charge_delay"] == 482 and h["shutdown_wait_time"] == 480


@pytest.mark.parametrize(
    ("level", "top", "watts"),
    [
        (1, 1500, 300),
        (5, 1500, 1500),
        (3, 1500, 900),
        (1, 1100, 300),
        (5, 1100, 1100),
        (4, 1100, 900),
        (5, None, 1100),
        (0, 1500, None),
        (6, 1500, None),
    ],
)
def test_charge_level_watts(level, top, watts):
    assert p.charge_level_watts(level, top) == watts


# --------------------------------------------------------------------------- write safety


@pytest.mark.parametrize("value", [0, 5, 480])
def test_shutdown_timer_is_never_writable(value):
    with pytest.raises(p.WriteRefused):
        p.build_write(68, value, AFERIY_HOLDING)


@pytest.mark.parametrize(
    ("reg", "value"),
    [
        (0, 1),
        (17, 20),
        (64, 1),
        (14, 1500),
        (15, 2),
        (27, 4),
        (13, 0),
        (13, 6),
        (63, 5001),
        (66, 501),
        (67, 599),
        (67, 1001),
        (24, True),
        (20, 21),
        (20, 0),
    ],
)
def test_out_of_range_writes_refused(reg, value):
    with pytest.raises(p.WriteRefused):
        p.build_write(reg, value, AFERIY_HOLDING)


def test_dc_current_needs_holding_and_respects_unit_max():
    with pytest.raises(p.WriteRefused):
        p.build_write(20, 10, None)
    small = list(AFERIY_HOLDING)
    small[17] = 12
    with pytest.raises(p.WriteRefused):
        p.build_write(20, 15, small)
    assert p.build_write(20, 12, small)[:6] == bytes((0x11, 6, 0, 20, 0, 12))


@pytest.mark.parametrize(
    ("reg", "value"), [(15, 1), (24, 0), (26, 1), (27, 3), (13, 5), (63, 5000), (66, 0), (67, 600)]
)
def test_allowed_writes(reg, value):
    frame = p.build_write(reg, value, AFERIY_HOLDING)
    assert len(frame) == 8 and p.crc16(frame[:-2]) == (frame[-2] << 8 | frame[-1])


def test_false_header_inside_data_does_not_stall():
    """A stray 11 04 .. 00 7D in the byte stream must not hold back a complete frame."""
    asm = p.FrameAssembler()
    frames = asm.feed(bytes.fromhex("11 04 00 00 00 7D 00") + ESPFBOT_INPUT, now=0)
    assert [f.function for f in frames] == [4]


def test_many_header_bytes_do_not_recurse():
    asm = p.FrameAssembler()
    assert asm.feed(b"\x11" * 5000, now=0) == []
    assert [f.function for f in asm.feed(ESPFBOT_HOLDING, now=0.1)] == [3]

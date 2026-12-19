#!/usr/bin/env python3
"""Turn an Astra serial debug log into an anonymised test fixture.

With its debug output enabled, the Astra module prints every Z packet it
sends (header, reports and CRC in hex) and the values it reads from the
scooter. This script rebuilds the packets from those prints, replaces what
identifies the owner (VIN, unit IDs, battery ID, position) with fixed
placeholders, recomputes the CRC and writes each packet with the module's
own readings as the expected values.

    python tools/anonymize_capture.py logs/my_capture.txt > tests/fixtures/my_capture.json

Check the output before committing it: nothing else from the log is copied,
but the report timestamps are kept.
"""

import json
import re
import sys
from pathlib import Path

# Size in bytes of each module, by its bit in the report mask.
MODULE_SIZE = {0: 2, 1: 18, 2: 4, 3: 4, 5: 1, 6: 4, 11: 5, 27: 20, 32: 46, 34: 106}
REPORT_HEADER = 17
STORED_REPORT = 0x10  # status flag: the report was queued, not sent live

FAKE_VIN = b"UCYS0000000000000"
FAKE_BATTERY_ID = (1234).to_bytes(4, "big")
FAKE_POSITION = ((45_464211).to_bytes(4, "big"), (9_191383).to_bytes(4, "big"))  # Milan cathedral

HEX = r"((?:[0-9A-F]{2} ?)+)"
RE_REPORT = re.compile(r"^Protocol X Report No\.(\d+):" + HEX + r"\s*$")
RE_PACKET = re.compile(r"^PKT HDR:" + HEX + r"\s*$")
RE_CRC = re.compile(r"^CRC: ?" + HEX + r"\s*$")
RE_FIRMWARE = re.compile(r"\$ASTRA;AT\d+;\d+;;([\d.]+);")
# The module's own readings, printed before each report.
READINGS = [
    ("batterySOC", re.compile(r"^Battery SoC:\s+(-?\d+)\s*$")),
    ("odo", re.compile(r"^Lifetime Odo km:\s+(-?\d+)\s*$")),
    ("batteryVoltage", re.compile(r"^Battery Voltage:\s+(-?[\d.]+) V\s*$")),
    ("batteryTempMax", re.compile(r"^Battery Max Temp:\s+(-?\d+) C\s*$")),
    ("batteryTempMin", re.compile(r"^Battery Min Temp:\s+(-?\d+) C\s*$")),
    ("ambientTemp", re.compile(r"^Ambient Temp C:\s+(-?\d+)\s*$")),
    ("astraBatterySOC", re.compile(r"^Batt:\s+[\d.]+V / (\d+)%")),
    ("supplyVoltage", re.compile(r"^Ext Volts:\s+([\d.]+)V\s*$")),
    ("heading", re.compile(r"^\s*head:\s+([\d.]+) degrees\s*$")),
]


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS, the checksum that ends every Z packet (big-endian)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def modules(report: bytes) -> dict[int, tuple[int, int]]:
    """Offset and size of each module in a report, from its mask."""
    mask = int.from_bytes(report[1:7], "big")
    offset, found = REPORT_HEADER, {}
    for bit in range(48):
        if mask >> bit & 1:
            if bit not in MODULE_SIZE:
                raise ValueError(f"undocumented module {bit} in mask {mask:012X}")
            found[bit] = (offset, MODULE_SIZE[bit])
            offset += MODULE_SIZE[bit]
    if offset != len(report):
        raise ValueError(f"mask {mask:012X} describes {offset} bytes, report has {len(report)}")
    return found


def anonymise(report: bytes) -> bytes:
    out = bytearray(report)
    for bit, (offset, size) in modules(report).items():
        if bit == 1:  # GNSS: latitude and longitude
            out[offset + 4 : offset + 12] = b"".join(FAKE_POSITION)
        elif bit == 27:  # SIM ICCID
            out[offset : offset + size] = b"0" * size
        elif bit == 32:  # scooter data: battery ID
            out[offset + 7 : offset + 11] = FAKE_BATTERY_ID
        elif bit == 34:  # unit IDs: VIN, then serial numbers
            out[offset : offset + size] = FAKE_VIN + bytes(size - len(FAKE_VIN))
    return bytes(out)


def read_capture(text: str) -> tuple[list[dict], int, str | None]:
    """Rebuild the packets printed in a debug log; returns (packets, unreadable, firmware)."""
    packets: list[dict] = []
    pending: list[tuple[int, bytes, dict]] = []
    header: bytes | None = None
    readings: dict[str, float] = {}
    unreadable = 0
    firmware = None
    for line in text.replace("\r", "").split("\n"):
        if firmware is None and (m := RE_FIRMWARE.search(line)):
            firmware = m.group(1)
        for key, pattern in READINGS:
            if m := pattern.match(line):
                readings[key] = float(m.group(1))
        if m := RE_REPORT.match(line):
            pending.append((int(m.group(1)), bytes.fromhex(m.group(2)), dict(readings)))
        elif m := RE_PACKET.match(line):
            header = bytes.fromhex(m.group(1))
        elif (m := RE_CRC.match(line)) and header is not None:
            crc = bytes.fromhex(m.group(1))
            count = header[3] if len(header) == 4 else 0
            reports = pending[-count:] if 0 < count <= len(pending) else []
            body = header + b"".join(r for _, r, _ in reports)
            # Debug lines interleave with the hex dump: keep only packets that rebuild exactly.
            if (
                reports
                and [n for n, _, _ in reports] == list(range(1, count + 1))
                and int.from_bytes(header[1:3], "big") == len(body) + 2
                and crc16_modbus(body).to_bytes(2, "big") == crc
            ):
                packets.append({"header": header, "reports": reports})
            else:
                unreadable += 1
            pending, header = [], None
    return packets, unreadable, firmware


def to_fixture(packets: list[dict]) -> list[dict]:
    fixture = []
    for packet in packets:
        reports = [anonymise(report) for _, report, _ in packet["reports"]]
        body = packet["header"] + b"".join(reports)
        expected = [
            None if report[16] & STORED_REPORT else readings
            for _, report, readings in packet["reports"]
        ]
        fixture.append(
            {"hex": (body + crc16_modbus(body).to_bytes(2, "big")).hex(), "expected": expected}
        )
    return fixture


def main() -> None:
    path = Path(sys.argv[1])
    packets, unreadable, firmware = read_capture(path.read_bytes().decode("latin-1"))
    print(f"{path.name}: {len(packets)} packets rebuilt, {unreadable} unreadable", file=sys.stderr)
    fixture = {"source": path.name, "firmware": firmware, "packets": to_fixture(packets)}
    json.dump(fixture, sys.stdout, indent=1)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

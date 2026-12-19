from tools.anonymize_capture import FAKE_VIN, crc16_modbus, read_capture, to_fixture

VIN = b"UCYS1111111111111"
LATITUDE = (45_123456).to_bytes(4, "big")
BATTERY_ID = (98765).to_bytes(4, "big")


def debug_log(stored: bool = False) -> str:
    """A minimal Astra debug log with one 200-byte packet (mask 0500000027)."""
    report = bytearray(194)
    report[1:7] = (0x0500000027).to_bytes(6, "big")
    report[16] = 0x11 if stored else 0x01  # IgnOn, plus 'stored' if asked
    report[17 + 2 + 4 : 17 + 2 + 8] = LATITUDE  # GNSS module starts after 2 bytes of power data
    report[42 + 7 : 42 + 11] = BATTERY_ID  # scooter module starts at 17 + 2 + 18 + 4 + 1
    report[88 : 88 + 17] = VIN  # unit IDs module starts at 42 + 46
    header = bytes([0x5A, 0, 200, 1])
    crc = crc16_modbus(header + report).to_bytes(2, "big")
    return "\n".join(
        [
            "Battery SoC:  56",
            "Lifetime Odo km:  12499",
            "PKT HDR:" + header.hex(" ").upper(),
            "Protocol X Report No.1:" + report.hex(" ").upper(),
            "CRC:" + crc.hex(" ").upper(),
        ]
    )


def test_packet_is_rebuilt_anonymised_with_a_valid_crc():
    packets, unreadable, _ = read_capture(debug_log())
    [packet] = to_fixture(packets)
    data = bytes.fromhex(packet["hex"])

    assert unreadable == 0
    assert len(data) == 200
    assert crc16_modbus(data[:-2]) == int.from_bytes(data[-2:], "big")
    for secret in (VIN, LATITUDE, BATTERY_ID):
        assert secret not in data
    assert FAKE_VIN in data
    assert packet["expected"] == [{"batterySOC": 56, "odo": 12499}]


def test_stored_report_has_no_expected_values():
    packets, _, _ = read_capture(debug_log(stored=True))
    assert to_fixture(packets)[0]["expected"] == [None]


def test_packet_with_a_wrong_crc_is_skipped():
    log = debug_log().rsplit("\n", 1)[0] + "\nCRC:00 00"
    packets, unreadable, _ = read_capture(log)
    assert packets == []
    assert unreadable == 1

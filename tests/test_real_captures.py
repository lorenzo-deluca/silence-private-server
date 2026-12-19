"""Replay Z packets captured from a real scooter (Astra firmware 7.0.61.35).

The expected values are what the Astra module itself printed on its debug
console while building each report. The fixtures come from
tools/anonymize_capture.py: identifiers and positions are replaced and the
CRC is recomputed. Stored (queued) reports have no expected values.
"""

import json
from pathlib import Path

import pytest

import helpers.messageParser as mp
from tools.anonymize_capture import MODULE_SIZE, REPORT_HEADER, crc16_modbus

CAPTURES = {
    path.stem: [
        (bytes.fromhex(p["hex"]), p["expected"]) for p in json.loads(path.read_text())["packets"]
    ]
    for path in sorted((Path(__file__).parent / "fixtures").glob("*.json"))
}
# Lengths of the single-report packets the parser knows (Z_protocol_message_decode.json).
KNOWN_LENGTHS = {94, 99, 200}
# The module reads its sensors a moment before it builds the report.
# Heading comes in 2-degree steps; the module prints a finer value, once 5.7 degrees apart.
TOLERANCE = {"batterySOC": 1, "batteryVoltage": 1.0, "ambientTemp": 1, "heading": 6}


def split_reports(packet: bytes) -> list[bytes]:
    reports, offset = [], 4
    for _ in range(packet[3]):
        mask = int.from_bytes(packet[offset + 1 : offset + 7], "big")
        size = REPORT_HEADER + sum(MODULE_SIZE[bit] for bit in range(48) if mask >> bit & 1)
        reports.append(packet[offset : offset + size])
        offset += size
    assert offset == len(packet) - 2, "reports do not fill the packet"
    return reports


@pytest.fixture
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(
        mp.pub, "sendMessage", lambda topic, **kw: calls.append(kw["scooter_status"])
    )
    return calls


def assert_matches(status: dict, expected: dict) -> None:
    for key, want in expected.items():
        if key not in status or status[key]["value"] == "None":  # not published, or reset when off
            continue
        assert status[key]["value"] == pytest.approx(want, abs=TOLERANCE.get(key, 0)), key


def first(predicate):
    return next((p, e) for packets in CAPTURES.values() for p, e in packets if predicate(p, e))


@pytest.mark.parametrize("name", CAPTURES)
def test_packets_have_valid_crc_and_documented_modules(name):
    for packet, _ in CAPTURES[name]:
        assert int.from_bytes(packet[1:3], "big") == len(packet)
        assert crc16_modbus(packet[:-2]) == int.from_bytes(packet[-2:], "big")
        assert len(split_reports(packet)) == packet[3]


@pytest.mark.parametrize("name", CAPTURES)
def test_published_values_match_the_module_readings(name, published):
    parser = mp.MessageParser()
    compared = 0
    for packet, expected in CAPTURES[name]:
        published.clear()
        parser.parse_message_from_scooter_protocol_Z(packet)
        if len(packet) in KNOWN_LENGTHS and expected[0] is not None:
            assert_matches(published[-1], expected[0])
            compared += 1
    assert compared > 40


@pytest.mark.xfail(reason="the parser picks the layout by packet length, not by the report mask")
def test_journey_stop_with_unit_ids_is_decoded(published):
    packet, expected = first(lambda p, e: len(p) == 205 and e[0] is not None)
    mp.MessageParser().parse_message_from_scooter_protocol_Z(packet)
    assert published
    assert_matches(published[-1], expected[0])
    assert published[-1]["odo"]["value"] == expected[0]["odo"]


@pytest.mark.xfail(reason="bundles mixing report sizes are dropped")
def test_live_report_of_a_mixed_bundle_is_published(published):
    packet, expected = first(lambda p, e: len({len(r) for r in split_reports(p)}) > 1 and e[-1])
    mp.MessageParser().parse_message_from_scooter_protocol_Z(packet)
    assert published
    assert_matches(published[-1], expected[-1])


@pytest.mark.xfail(reason="the CRC is not verified")
def test_packet_with_a_bad_crc_is_rejected(published):
    packet, _ = first(lambda p, e: len(p) == 94 and e[0] is not None)
    corrupted = bytearray(packet)
    corrupted[46] ^= 0xFF  # battery state of charge
    mp.MessageParser().parse_message_from_scooter_protocol_Z(bytes(corrupted))
    assert published == []

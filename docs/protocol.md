# The Astra protocol

What the Astra telematics module of the Silence S01 and SEAT MÓ sends, and what this server reads from it. Nobody published a specification: everything here was reverse-engineered by the community (see [Credits](#credits)) and checked against serial debug captures of a real module (firmware 7.0.61.35). Anonymised copies of those captures live in `tests/fixtures/` and run in CI.

Where the sources disagree, [Open questions](#open-questions) lists the conflict. Treat everything else as "known to work", not as "official".

## Session

1. The module opens a TCP connection to the configured host (`$IPAD1`, default port 38955).
2. It logs in with a text line: `$ASTRA;AT400;<IMEI>;;<firmware>;Z;0\r\n`. The server checks the IMEI and answers with one ACK byte, `0x06`. In bridge mode the server lets the Silence cloud answer first, for up to 10 seconds; without an answer it accepts the login itself and tries the cloud again every minute.
3. The module sends binary **Z packets** (below). The server acknowledges each with `0x06`. Unacknowledged data is re-sent later, often bundled with newer reports.
4. Commands from the server are text lines ending in `\r\n` (see [Commands](#commands)). The module replies with text lines.

To watch a session without a scooter, run the [simulator](simulator.md).

The IMEI is the only credential and the link is not encrypted: see [SECURITY.md](../SECURITY.md).

## Z packet

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `Z` (0x5A) |
| 1 | 2 | Length of the whole packet, big-endian |
| 3 | 1 | Number of reports *n* |
| 4 | … | *n* reports, back to back |
| end − 2 | 2 | CRC-16/MODBUS of every byte before it, big-endian |

Seen in the captures: 94, 99, 200 and 205 bytes for one report; 182, 288 and 376 bytes for bundles.

## Report

Every report starts with a 17-byte header:

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | Message number, counts up |
| 1 | 6 | Module mask: bit *k* set means module *k* follows |
| 7 | 4 | Timestamp, seconds since 1980-01-06 (GPS epoch), UTC |
| 11 | 4 | Reason flags (why the report was sent, more than one possible) |
| 15 | 2 | Status flags |

The modules follow in ascending bit order, with no separators:

| Bit | Module | Size | Content |
|---|---|---|---|
| 0 | Module power | 2 | Astra backup battery: voltage (÷5 V), charge (%) |
| 1 | GNSS | 18 | GNSS time, latitude and longitude (÷10⁶ °), speed, max speed, heading, altitude, trip distance |
| 2 | Digital I/O | 4 | Two 16-bit words |
| 3 | Analogue inputs | 4 | Two 16-bit ADC readings |
| 5 | Signal quality | 1 | Satellites used and mobile signal |
| 6 | GSM network | 4 | MCC, MNC |
| 11 | Journey stop | 5 | Total distance (3 bytes, km), total runtime (2 bytes, h) |
| 27 | Unknown | 20 | ASCII, meaning unknown |
| 32 | Scooter (CAN) | 46 | See below |
| 34 | Unit IDs | 106 | VIN (17 ASCII), ECU and BMS IDs and firmware hashes, battery ID |

Masks seen on a real scooter:

| Mask | Modules | Report size | Packet size | When |
|---|---|---|---|---|
| `000100000027` | 0, 1, 2, 5, 32 | 88 | 94 | Periodic report |
| `000100000827` | + 11 | 93 | 99 | Journey stop |
| `000500000027` | + 34 | 194 | 200 | With unit IDs |
| `000500000827` | + 11, 34 | 199 | 205 | Journey stop with unit IDs |

### Module 1: GNSS

Offsets are inside the module; ✓ marks the fields the parser reads.

| Offset | Size | Field | Scale | |
|---|---|---|---|---|
| 0 | 4 | GNSS time | seconds since the GPS epoch | |
| 4 | 4 | Latitude, signed | ÷10⁶ ° | ✓ |
| 8 | 4 | Longitude, signed | ÷10⁶ ° | ✓ |
| 12 | 1 | Speed | | |
| 13 | 1 | Max speed of the journey | | |
| 14 | 1 | Heading, clockwise from north | ×2 ° (2° steps) | ✓ |
| 15 | 1 | Altitude | | |
| 16 | 2 | Trip distance | | |

The heading scale is confirmed by the captures: on 120 of 121 live reports the byte times two is within 2° of the heading the module prints.

### Module 32: scooter

Offsets are inside the module. The parser reads the fields marked ✓.

| Offset | Size | Field | Scale | |
|---|---|---|---|---|
| 0 | 1 | Battery state of charge | % | ✓ |
| 1 | 1 | Battery max temperature | °C | ✓ |
| 2 | 1 | Battery min temperature | °C | ✓ |
| 3 | 2 | Battery voltage | ÷10 V | ✓ |
| 5 | 2 | Battery current, signed | ÷10 A | ✓ |
| 7 | 4 | Battery ID | | |
| 11 | 1 | BMS warning flags | | |
| 12 | 1 | BMS error flags | | |
| 13 | 2 | Motor temperature | ÷10 °C | ✓ |
| 15 | 2 | Motor controller temperature | ÷10 °C | ✓ |
| 17 | 1 | Speed shown on the dashboard | km/h | ✓ |
| 18 | 1 | Remaining range | km | ✓ |
| 19 | 4 | Unknown counter | | |
| 23 | 4 | Energy charged, total | kWs (÷3600 kWh) | ✓ |
| 27 | 4 | Energy regenerated, total | kWs | ✓ |
| 31 | 4 | Energy consumed, total | kWs | ✓ |
| 35 | 1 | Ambient temperature | °C | ✓ |
| 36 | 1 | Status: 0 off, 1 BMS, 2 ignition, 3 stopped, 4 moving, 6 charging | | ✓ |
| 37 | 1 | Unknown, always 0 | | |
| 38 | 3 | Odometer | km | ✓ |
| 41 | 1 | ECU errors | | |
| 42 | 1 | Unknown, always 0 | | |
| 43 | 1 | Outputs: bit 7 hazard, 3 low beam, 2 high beam, 1 right and 0 left indicator | | |
| 44 | 1 | Bits 4–5 drive mode (1 ECO, 2 SPORT, 3 CITY), bit 3 sidestand, bit 0 ready | | |
| 45 | 1 | Unknown | | |

### Flags

Reason flags, bit 31 to 0: motion, reserved, bike fall, Scutum, gritter, tow end, tamper alarm, carrier, CAN bus, GPS reacquired, deceleration, cornering, acceleration, collision, unauthorised drive, tow event, overspeed, power on, idle on, idle end, idle start, external battery, low battery, heading change, journey stop, journey start, external I/O, panic, geofence, polled, distance, timed.

Status flags, bit 9 to 0: luggage compartment, GPS jamming, RS-232 error, immobiliser, stored report, stored (1) or live (0) report, roaming, GPS invalid, privacy mode, ignition on.

## What the parser does

`helpers/messageParser.py` picks the byte offsets from the packet length, using the table in `helpers/Z_protocol_message_decode.json`, and publishes the values defined in `scooter_status_definition.json`. Known gaps, each pinned by a strict `xfail` test in `tests/test_real_captures.py`:

- 205-byte packets (journey stop with unit IDs) are not decoded.
- A bundle that mixes report sizes is dropped as malformed.
- The CRC is not checked.

Bundles are re-sent by the module until acknowledged and describe the past: the parser drops duplicates and publishes only the odometer from them, not the motion state.

## Text frames

| Frame | Meaning |
|---|---|
| `$ASTRA;AT400;<IMEI>;;<firmware>;Z;0` | Login (also `AT402`) |
| `$STMS,…` | Snapshot answer to `$STMS`. Fields 2–6: state of charge, max and min battery temperature, voltage ÷10, current ÷10; 13: range; 15–17: energy charged, regenerated, consumed (kWs); 18: ambient temperature; last: VIN |
| `$RCAN,<id>,<len>,<b0>,…,<b7>,OK` | Answer to a CAN read, bytes in hex |

CAN IDs read with `$RCAN` (multi-byte values are little-endian):

| ID | Content |
|---|---|
| 0x181 | BMS current, bytes 6–7, signed, ÷10 A |
| 0x182 | BMS flags, byte 0 |
| 0x185–0x188 | Cell voltages 1–14, two bytes each, mV |
| 0x189 | Three battery temperature probes, bytes 2–7, ÷100 °C |
| 0x280 | Byte 0: ready (bit 0), sidestand (bit 3), drive mode (bits 4–5); byte 1: hazard lights (bit 0) |
| 0x300 | Range in the current drive mode, byte 1, km |
| 0x371 | Controller bus voltage, bytes 6–7, ÷10 V |
| 0x381 | Motor power, bytes 2–3, signed |
| 0x391 | Motor speed, bytes 4–5, rpm |

## Commands

Defined in `helpers/commands_definition.json`:

| Command | Sent to the module |
|---|---|
| `TURN_ON_SCOOTER` | `$PWON,4` |
| `TURN_OFF_SCOOTER`, `STOP_FLASH` | `$PWON,0` |
| `OPEN_SEAT` | `$TCOP` |
| `FLASH` | `$FIND,0,19,1,30,1` |
| `BEEP_FLASH` | `$FIND,0,35,1,30,0` |
| `POLL` | `$POLL` (send a report now) |
| `SYNC` | `$STMS` (send a snapshot now) |

The module answers `$<name>,OK` or, when it does not carry the command out, `$<name>,ER`: the captures show both for `$PWON`, `$TCOP` and `$FIND`, and do not tell why. The server sends its `$RCAN,<id>` reads without the `\r\n`, several back to back, and the module answers each.

Module configuration over the serial port: `$IPAD1,<host>` and `$PORT1,<port>`.

## Open questions

- **Bike fall**: bit 29 of the reason flags for ReportX, bit 30 for the community spreadsheet. No capture contains the event.
- **Odometer width**: the spreadsheet and the parser read 4 bytes from offset 37, ReportX reads an unknown byte and then 3 bytes. Offset 37 is 0 in every captured report, so both give the same number.
- **Ready bit**: ReportX calls bit 0 of offset 44 "in motion", but it is 1 in captures of a stopped scooter in status 3. The parser calls it `driveReady`.
- **Status 5** is treated as "off" by the parser but appears in no source.
- **`$STMS`** fields 1, 7–12 and 14 are not decoded.

## Credits

- The ReportX description by members of the [elektroroller-forum.de](https://www.elektroroller-forum.de/viewforum.php?f=128) community.
- The community decode spreadsheet started by Andrea Gasparini.
- Extended CAN and `$STMS` decoding contributed by [@noiwid](https://github.com/noiwid) and [@Balou866](https://github.com/Balou866).

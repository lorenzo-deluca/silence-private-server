#!/usr/bin/env python3
"""A scooter that is not there: plays the Astra module against a running server.

It logs in with an IMEI, sends Z reports built from a state you change in a
web page, and answers the commands of the server ($PWON, $TCOP, $FIND, $POLL,
$STMS, $RCAN) the way a real module was seen to answer. Reports the server
does not acknowledge are sent again, bundled with newer ones, like the real
module does. Standard library only.

    python -m tools.scooter_simulator --imei 860000000000000 --server 127.0.0.1:38955

then open http://127.0.0.1:8765. See docs/simulator.md.
"""

import argparse
import collections
import json
import math
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools.anonymize_capture import FAKE_VIN, crc16_modbus

PAGE = Path(__file__).with_suffix(".html")
FIRMWARE = "7.0.61.35"  # the firmware of the captures in tests/fixtures
ACK = b"\x06"
GPS_EPOCH = 315964800  # 1980-01-06 00:00 UTC as Unix time
MAX_BACKLOG = 10  # reports kept while the server does not acknowledge

OFF, IGNITION, STOPPED, MOVING, CHARGING = 0, 2, 3, 4, 6
STATUS_NAMES = {
    OFF: "Off",
    IGNITION: "Ignition on",
    STOPPED: "Stopped",
    MOVING: "Moving",
    CHARGING: "Charging",
}
DRIVE_MODES = {"ECO": 1, "SPORT": 2, "CITY": 3}

# Reason and status flags of a report (docs/protocol.md).
TIMED, POLLED, JOURNEY_START, POWER_ON, MOTION = 1 << 0, 1 << 2, 1 << 6, 1 << 14, 1 << 31
JOURNEY_STOP = 1 << 7 | 1 << 28  # the real module sets the Scutum bit with it
REASONS = {TIMED: "timed", POLLED: "polled", JOURNEY_START: "journey start", POWER_ON: "power on"}
IGNITION_FLAG, STORED_FLAG = 1 << 0, 1 << 4

# Rough physics, enough to look alive on a dashboard.
BATTERY_KWH, KWH_PER_KM, CHARGER_KW = 5.6, 0.045, 0.6

# What the page can change: default value, then the allowed range or choices.
CONTROLS: dict[str, tuple] = {
    "power": (False, None),
    "charging": (False, None),
    "sidestand": (True, None),
    "hazard": (False, None),
    "battery_in": (True, None),
    "movement_alarm": (False, None),
    "drive_mode": ("CITY", tuple(DRIVE_MODES)),
    "speed": (0, (0, 120)),
    "heading": (0, (0, 358)),
    "soc": (80.0, (0, 100)),
    "odo": (12345.0, (0, 999999)),
    "latitude": (45.464211, (-89, 89)),  # Milan cathedral, the placeholder of the fixtures
    "longitude": (9.191383, (-180, 180)),
    # Not below zero: how the CAN probes encode a negative temperature is not known.
    "battery_temp": (22, (0, 60)),
    "motor_temp": (25, (-30, 150)),
    "inverter_temp": (24, (-30, 150)),
    "ambient_temp": (18, (-30, 60)),
}


def validated(changes: dict) -> dict:
    """Known controls only, of the right type and inside their range: the page is not trusted."""
    clean = {}
    for key, value in changes.items():
        if key not in CONTROLS:
            raise ValueError(f"unknown control {key!r}")
        default, limits = CONTROLS[key]
        if isinstance(default, bool):
            valid = isinstance(value, bool)
        elif isinstance(default, str):
            valid = value in limits
        else:
            valid = (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and math.isfinite(value)
            )
            if valid:
                value = type(default)(min(max(value, limits[0]), limits[1]))
        if not valid:
            raise ValueError(f"bad value for {key}: {value!r}")
        clean[key] = value
    return clean


def status(s: dict) -> int:
    if s["charging"]:
        return CHARGING
    if not s["power"]:
        return OFF
    if s["speed"]:
        return MOVING
    return IGNITION if s["sidestand"] else STOPPED


def derived(s: dict) -> dict:
    """What the scooter measures, worked out from the controls."""
    voltage = 46 + s["soc"] * 0.12  # 14 cells in series
    current = 10.0 if s["charging"] else -(0.5 + s["speed"] * 0.9) if s["power"] else 0.0
    return {
        "status": status(s),
        "voltage": round(voltage, 1),
        "current": round(current, 1),  # negative while discharging
        "range": round(s["soc"] * 1.33),
        "motor_rpm": s["speed"] * 13,
        "motor_power": s["speed"] * 60,
        "ready": int(status(s) in (STOPPED, MOVING)),
    }


def kws(kwh: float) -> int:
    return round(kwh * 3600)


def build_report(s: dict, number: int, reason: int, unit_ids: bool = False) -> bytes:
    """One report as in docs/protocol.md: a 17-byte header, then the modules its mask names."""
    d = derived(s)
    gps_time = int(time.time()) - GPS_EPOCH
    mode_byte = DRIVE_MODES[s["drive_mode"]] << 4 | s["sidestand"] << 3 | d["ready"]
    modules = {
        0: bytes([61 if s["battery_in"] else 0, 80]),  # supply voltage x5 (12.2 V), backup %
        1: struct.pack(  # GNSS
            ">IiiBBBBH",
            gps_time,
            round(s["latitude"] * 1e6),
            round(s["longitude"] * 1e6),
            s["speed"],
            s["speed"],
            s["heading"] // 2,
            0,
            0,
        ),
        2: bytes(4),  # digital I/O
        5: b"\x58",  # satellites and mobile signal, the value seen most in the captures
        32: struct.pack(  # scooter
            ">BbbHhIBBhhBBIIIIbBIBBBBB",
            round(s["soc"]),
            s["battery_temp"] + 2,
            s["battery_temp"],
            round(d["voltage"] * 10),
            round(d["current"] * 10),
            1234,  # battery ID
            0,
            0,
            s["motor_temp"] * 10,
            s["inverter_temp"] * 10,
            s["speed"],
            d["range"],
            0,
            kws(s["charged"]),
            kws(s["regenerated"]),
            kws(s["discharged"]),
            s["ambient_temp"],
            d["status"],
            round(s["odo"]),  # an unknown zero byte, then the 3-byte odometer
            0,
            0,
            s["hazard"] << 7,
            mode_byte,
            0,
        ),
    }
    if (reason & JOURNEY_STOP) == JOURNEY_STOP:
        modules[11] = round(s["odo"]).to_bytes(3, "big") + bytes(2)  # distance, runtime
    if unit_ids:
        modules[34] = FAKE_VIN.ljust(106, b"\0")
    mask = sum(1 << bit for bit in modules)
    flags = IGNITION_FLAG if d["status"] not in (OFF, CHARGING) else 0
    header = struct.pack(">B6sIIH", number % 256, mask.to_bytes(6, "big"), gps_time, reason, flags)
    return header + b"".join(modules[bit] for bit in sorted(modules))


def build_packet(reports: list[bytes]) -> bytes:
    body = b"".join(reports)
    packet = b"Z" + (len(body) + 6).to_bytes(2, "big") + bytes([len(reports)]) + body
    return packet + crc16_modbus(packet).to_bytes(2, "big")


def rcan(s: dict, can_id: str) -> str:
    """Answer to $RCAN,<id>: eight data bytes in hex, values little-endian."""
    d = derived(s)
    cells = [round(d["voltage"] / 14 * 1000) + n % 3 for n in range(14)]
    probes = [(s["battery_temp"] + n) * 100 for n in range(3)]
    mode_byte = DRIVE_MODES[s["drive_mode"]] << 4 | s["sidestand"] << 3 | d["ready"]
    frames = {
        "181": bytes(6) + struct.pack("<h", round(d["current"] * 10)),
        "182": bytes(8),  # BMS flags: none raised
        "185": struct.pack("<4H", *cells[0:4]),
        "186": struct.pack("<4H", *cells[4:8]),
        "187": struct.pack("<4H", *cells[8:12]),
        "188": struct.pack("<2H", *cells[12:14]) + bytes(4),
        "189": bytes(2) + struct.pack("<3H", *probes),
        "280": bytes([mode_byte, s["hazard"]]) + bytes(6),
        "300": bytes([0, d["range"]]) + bytes(6),
        "371": bytes(6) + struct.pack("<H", round(d["voltage"] * 10)),
        "381": bytes(2) + struct.pack("<h", d["motor_power"]) + bytes(4),
        "391": bytes(4) + struct.pack("<H", d["motor_rpm"]) + bytes(2),
    }
    if d["status"] == OFF or can_id not in frames:  # the CAN bus sleeps with the scooter
        return "$RCAN,ER"
    return f"$RCAN,{can_id},8," + ",".join(f"{byte:02X}" for byte in frames[can_id]) + ",OK"


def stms(s: dict) -> str:
    """Answer to $STMS; fields 1, 7-12 and 14 are not understood and sent as 0."""
    d = derived(s)
    fields = [
        0,
        round(s["soc"]),
        s["battery_temp"] + 2,
        s["battery_temp"],
        round(d["voltage"] * 10),
        round(d["current"] * 10),
        *[0] * 6,
        d["range"],
        0,
        kws(s["charged"]),
        kws(s["regenerated"]),
        kws(s["discharged"]),
        s["ambient_temp"],
    ]
    sim_card = f"{'0' * 19}F,+000000000000"  # ICCID and phone number
    return "$STMS," + ",".join(map(str, fields)) + f",{sim_card},{FAKE_VIN.decode()}"


class Simulator:
    """The scooter and its link to the server.

    One lock guards everything: the page and the link thread both change the state.
    """

    def __init__(self, imei: str, server: tuple[str, int], interval: float = 10):
        self.imei, self.server, self.interval = imei, server, interval
        self.state = {key: default for key, (default, _) in CONTROLS.items()}
        self.state.update(charged=331.5, regenerated=28.2, discharged=321.8)  # kWh
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.sock: socket.socket | None = None
        self.link = "offline"
        self.connect = True  # what the page asked for
        self.next_connect = 0.0
        self.rx = b""
        self.backlog: list[bytes] = []  # reports the server has not acknowledged yet
        self.in_flight: collections.deque[int] = collections.deque()  # reports in each sent packet
        self.ids_due = False  # send the unit IDs (VIN) once per login
        self.number = 0
        self.seat_open_until = self.flash_until = 0.0
        self.beep = False
        self.counters = {"packets": 0, "acknowledged": 0, "commands": 0}
        self.log: collections.deque[tuple[int, str, str, str]] = collections.deque(maxlen=200)
        self.last_tick = self.last_report = time.monotonic()

    def note(self, kind: str, text: str) -> None:
        number = self.log[-1][0] + 1 if self.log else 1
        self.log.append((number, time.strftime("%H:%M:%S"), kind, text))

    # --- the scooter -------------------------------------------------------

    def apply(self, changes: dict) -> None:
        """Change controls as a rider would, and report what a real module reports."""
        s = self.state
        before = status(s)
        s.update(changes)
        if changes.get("speed"):  # riding needs power, no charger and the stand up
            s.update(power=True, charging=False, sidestand=False)
        elif not s["power"] or s["charging"] or s["sidestand"]:
            s["speed"] = 0
        after = status(s)
        if after == MOVING != before:
            self.report(JOURNEY_START)
        elif before == MOVING != after:
            self.report(JOURNEY_STOP)
        else:
            self.report(POWER_ON if before == OFF != after else TIMED)

    def tick(self) -> None:
        """Let time pass: ride, charge, and send the periodic report."""
        now = time.monotonic()
        hours, self.last_tick = (now - self.last_tick) / 3600, now
        s = self.state
        if s["speed"]:
            km = s["speed"] * hours
            north = km / 111.32 * math.cos(math.radians(s["heading"]))
            east = km / 111.32 * math.sin(math.radians(s["heading"]))
            s["odo"] += km
            s["latitude"] = min(max(s["latitude"] + north, -89), 89)
            s["longitude"] += east / math.cos(math.radians(s["latitude"]))
            s["longitude"] = (s["longitude"] + 180) % 360 - 180
            s["discharged"] += km * KWH_PER_KM
            s["soc"] = max(0.0, s["soc"] - km * KWH_PER_KM / BATTERY_KWH * 100)
            if not s["soc"]:
                self.apply({"speed": 0})  # empty battery
        elif s["charging"] and s["soc"] < 100:
            s["charged"] += CHARGER_KW * hours
            s["soc"] = min(100.0, s["soc"] + CHARGER_KW * hours / BATTERY_KWH * 100)
        if now - self.last_report >= self.interval:
            self.report()

    def command(self, text: str) -> None:
        """Obey a command of the server; the answers are those seen in real captures."""
        self.counters["commands"] += 1
        name, _, arguments = text[1:].partition(",")
        parts = arguments.split(",")
        now = time.monotonic()
        change, poll, reply = None, False, f"${name},OK"
        if name == "RCAN":
            reply = rcan(self.state, arguments)
        elif name == "STMS" and not arguments:
            reply = stms(self.state)
        elif name == "PWON" and arguments in ("4", "0"):
            change = {"power": arguments == "4"}
            self.flash_until = 0  # $PWON,0 is also how the server stops the flashing
        elif name == "TCOP" and not arguments:
            self.seat_open_until = now + 5
        elif name == "FIND" and len(parts) == 5 and parts[3].isdigit():
            # Assumed from the two commands the server sends: 35 adds the horn, field 4 is seconds.
            self.flash_until, self.beep = now + int(parts[3]), parts[1] == "35"
        elif name == "POLL" and not arguments:
            poll = True
        else:
            reply = f"${name},ER"
        shown = reply.removeprefix(f"{text},8,")  # a CAN answer: its data bytes are enough
        self.note("rx", f"{text}  →  {shown if len(shown) < 60 else shown[:57] + '…'}")
        self.send(reply.encode() + b"\r\n")
        if change:
            self.apply(change)
        if poll:
            self.report(POLLED)

    # --- the link ----------------------------------------------------------

    def report(self, reason: int = TIMED) -> None:
        """Build a report and send it, with those kept while the link was down."""
        why = REASONS.get(reason, "journey stop")
        waiting = len(self.backlog) - sum(self.in_flight)  # kept while the link was down
        # The VIN travels in a longer report, and the server only decodes it when it comes
        # alone: not in a bundle, not with a journey stop (see docs/protocol.md).
        unit_ids = self.ids_due and self.sock is not None and not waiting and reason != JOURNEY_STOP
        if self.state["movement_alarm"]:
            reason |= MOTION
        self.backlog.append(build_report(self.state, self.number, reason, unit_ids))
        self.number += 1
        self.last_report = time.monotonic()
        if self.sock is not None and len(self.in_flight) >= MAX_BACKLOG:
            self.drop("The server stopped acknowledging")
        if self.sock is None:
            del self.backlog[:-MAX_BACKLOG]
            self.note("info", f"Link down: report kept ({len(self.backlog)} waiting)")
            return
        # Like the real module: what waited goes out with the new report, flagged as stored.
        first = len(self.backlog) - 1 - waiting
        stored = [r[:16] + bytes([r[16] | STORED_FLAG]) + r[17:] for r in self.backlog[first:-1]]
        self.backlog[first:-1] = stored
        packet = build_packet([*stored, self.backlog[-1]])
        self.in_flight.append(len(stored) + 1)
        self.ids_due = self.ids_due and not unit_ids
        self.counters["packets"] += 1
        what = f"{len(stored)} stored + {why}" if stored else why + (", with VIN" * unit_ids)
        self.note("tx", f"Z packet, {len(packet)} bytes ({what})")
        self.send(packet)

    def send(self, data: bytes) -> None:
        if self.sock is not None:
            try:
                self.sock.sendall(data)
            except OSError as error:
                self.drop(f"Link lost: {error}")

    def drop(self, why: str) -> None:
        if self.sock is not None:
            self.sock.close()
            self.note("info", why)
        self.in_flight.clear()  # whatever was not acknowledged goes out again at the next login
        self.sock, self.link, self.rx = None, "offline", b""

    def login(self) -> None:
        """Connect and log in; not under the lock, the server may take seconds to answer."""
        self.link = "connecting"
        sock: socket.socket | None = None
        problem = "the server did not accept the login: is this IMEI in its IMEI_List?"
        try:
            sock = socket.create_connection(self.server, timeout=5)
            sock.sendall(f"$ASTRA;AT400;{self.imei};;{FIRMWARE};Z;0\r\n".encode())
            sock.settimeout(15)  # in bridge mode the server asks the Silence cloud first
            accepted = sock.recv(1) == ACK
        except OSError as error:
            accepted, problem = False, f"cannot reach the server: {error}"
        with self.lock:
            if accepted and self.connect and sock is not None:
                sock.settimeout(0.2)
                self.sock, self.link, self.ids_due = sock, "online", True
                self.note("info", "Logged in")
                self.report()
                return
            if sock is not None:
                sock.close()
            self.link, self.next_connect = "offline", time.monotonic() + 5
            if not self.log or problem not in self.log[-1][3]:  # do not repeat it at every retry
                self.note("info", f"Login failed, retrying every 5 s: {problem}")

    def feed(self, data: bytes, idle: bool) -> None:
        """Split what the server sent into ACK bytes and $ commands.

        The server sends some commands without a line end ($RCAN,185$RCAN,186...), so a
        command also ends where the next one starts, or when nothing follows (idle).
        """
        self.rx += data
        while self.rx:
            if self.rx[:1] == ACK:
                self.rx = self.rx[1:]
                if self.in_flight:  # otherwise a keep-alive, or the ACK of a text answer
                    del self.backlog[: self.in_flight.popleft()]
                    self.counters["acknowledged"] += 1
                    self.note("rx", "ACK: packet delivered")
            elif self.rx[:1] != b"$":
                self.rx = self.rx[1:]  # line ends between commands
            else:
                end = next((i for i in range(1, len(self.rx)) if self.rx[i] in b"$\r\n\x06"), None)
                if end is None and not idle:
                    return  # the rest of the command is still on its way
                text, self.rx = self.rx[:end], self.rx[end or len(self.rx) :]
                self.command(text.decode("ascii", "replace"))

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                with self.lock:
                    self.tick()
                    sock = self.sock
                if sock is None:
                    if self.connect and time.monotonic() >= self.next_connect:
                        self.login()
                    else:
                        self.stopping.wait(0.2)
                    continue
                try:
                    data = sock.recv(4096)
                except TimeoutError:
                    data = None
                with self.lock:
                    if data == b"":
                        self.drop("The server closed the connection")
                    else:
                        self.feed(data or b"", idle=data is None)
            except OSError as error:
                with self.lock:
                    self.drop(f"Link lost: {error}")
            except Exception as error:  # keep the scooter alive and show the bug on the page
                with self.lock:
                    self.note("info", f"Simulator error: {error!r}")
                self.stopping.wait(1)

    # --- the page ----------------------------------------------------------

    def handle(self, request: object) -> None:
        """A request of the page: {"action": ...}, or controls to change."""
        if not isinstance(request, dict):
            raise ValueError("expected a JSON object")
        with self.lock:
            action = request.pop("action", None)
            if action == "connect":
                self.connect, self.next_connect = True, 0.0
            elif action == "disconnect":
                self.connect = False
                self.drop("Link switched off")
            elif action == "report":
                self.report()
            elif action is not None:
                raise ValueError(f"unknown action {action!r}")
            if request:
                self.apply(validated(request))

    def snapshot(self) -> dict:
        with self.lock:
            now = time.monotonic()
            indicators = {
                "status_name": STATUS_NAMES[status(self.state)],
                "seat_open": now < self.seat_open_until,
                "flashing": now < self.flash_until,
                "beeping": now < self.flash_until and self.beep,
            }
            return {
                "imei": self.imei,
                "server": f"{self.server[0]}:{self.server[1]}",
                "link": self.link,
                "connect": self.connect,
                "state": self.state | derived(self.state) | indicators,
                "counters": self.counters | {"waiting": len(self.backlog)},
                "log": list(self.log),
            }


class Page(BaseHTTPRequestHandler):
    simulator: Simulator

    def log_message(self, format, *args):  # the page asks every second: keep the console quiet
        pass

    def answer(self, code: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.answer(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api":
            self.answer(200, json.dumps(self.simulator.snapshot()).encode())
        else:
            self.answer(404, b"{}")

    def do_POST(self):
        try:
            # JSON only: a form on another site cannot send it, so no other page drives the scooter.
            if self.path != "/api" or self.headers.get("Content-Type") != "application/json":
                raise ValueError("POST JSON to /api")
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 10_000:
                raise ValueError("bad request size")
            self.simulator.handle(json.loads(self.rfile.read(length)))
        except ValueError as error:
            self.answer(400, json.dumps({"error": str(error)}).encode())
        else:
            self.answer(200, json.dumps(self.simulator.snapshot()).encode())


def address(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    return host, int(port)


def imei(text: str) -> str:
    if not text.isdigit():
        raise argparse.ArgumentTypeError("the IMEI is a string of digits")
    return text


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Simulate a scooter against a running server.")
    parser.add_argument(
        "--imei", type=imei, default="860000000000000", help="must be in the server's IMEI_List"
    )
    parser.add_argument(
        "--server", type=address, default="127.0.0.1:38955", help="host:port of the server"
    )
    parser.add_argument(
        "--listen", type=address, default="127.0.0.1:8765", help="host:port of the web page"
    )
    parser.add_argument("--interval", type=float, default=10, help="seconds between reports")
    args = parser.parse_args(argv)

    Page.simulator = Simulator(args.imei, args.server, args.interval)
    threading.Thread(target=Page.simulator.run, daemon=True).start()
    with ThreadingHTTPServer(args.listen, Page) as web:
        print(f"Scooter {args.imei} -> {args.server[0]}:{args.server[1]}")
        print(f"Open http://{args.listen[0]}:{web.server_port}  (Ctrl+C to stop)")
        try:
            web.serve_forever()
        except KeyboardInterrupt:
            print()


if __name__ == "__main__":
    main()

"""The scooter simulator, checked against the server it is meant to exercise.

Whatever the simulator encodes is read back by the real parser, and a whole
session (login, reports, commands, CAN polling, a link drop) runs against the
real TCP server: this is also the test of the server's connection loop.
"""

import contextlib
import http.client
import json
import socket
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from pubsub import pub

import helpers.messageParser as mp
import services.SilenceServerService as server_module
from helpers.constants import TOPIC_COMMAND_RECEIVED, TOPIC_SCOOTER_STATUS, scooter_topic
from services.SilenceServerService import SilenceServerService
from tools import scooter_simulator as sim
from tools.anonymize_capture import FAKE_VIN, crc16_modbus, modules

IMEI = "860000000000042"


def state(**changes):
    return {key: default for key, (default, _) in sim.CONTROLS.items()} | {
        "charged": 10.0,
        "regenerated": 2.0,
        "discharged": 8.0,
        **changes,
    }


@pytest.mark.parametrize(
    ("reason", "unit_ids", "size"),
    [(sim.TIMED, False, 94), (sim.JOURNEY_STOP, False, 99), (sim.TIMED, True, 200)],
)
def test_the_parser_reads_back_what_the_simulator_encodes(monkeypatch, reason, unit_ids, size):
    published = []
    monkeypatch.setattr(mp.pub, "sendMessage", lambda topic, **kw: published.append(kw))
    s = state(power=True, sidestand=False, speed=47, heading=310, soc=100.0, ambient_temp=-5)
    s.update(latitude=-33.865143, longitude=151.209900, odo=20321.4, motor_temp=61)

    report = sim.build_report(s, 7, reason, unit_ids)
    packet = sim.build_packet([report])
    mp.MessageParser().parse_message_from_scooter_protocol_Z(packet)

    assert len(packet) == size
    assert crc16_modbus(packet[:-2]) == int.from_bytes(packet[-2:], "big")
    assert modules(report)  # the mask describes exactly the bytes that follow
    values = {key: entry["value"] for key, entry in published[-1]["scooter_status"].items()}
    assert values["status"] == sim.MOVING
    assert (values["speed"], values["heading"], values["odo"]) == (47, 310, 20321)
    assert (values["latitude"], values["longitude"]) == (-33.865143, 151.2099)
    assert (values["batterySOC"], values["range"]) == (100, 133)  # above 127: read unsigned
    assert (values["batteryVoltage"], values["batteryCurrent"]) == (58.0, -42.8)
    assert (values["batteryTempMin"], values["batteryTempMax"]) == (22, 24)
    assert (values["motorTemp"], values["inverterTemp"], values["ambientTemp"]) == (61, 24, -5)
    assert (values["chargedEnergy"], values["DischargedEnergy"]) == (10, 8)
    assert (values["batteryIn"], values["movementAlarm"]) == (1, 0)
    if unit_ids:
        assert values["VIN"] == FAKE_VIN.decode()


def test_page_input_is_validated():
    assert sim.validated({"speed": 500, "soc": -3, "power": True, "drive_mode": "ECO"}) == {
        "speed": 120,
        "soc": 0.0,
        "power": True,
        "drive_mode": "ECO",
    }
    for bad in ({"speed": float("nan")}, {"power": "yes"}, {"drive_mode": "LUDICROUS"}, {"x": 1}):
        with pytest.raises(ValueError, match=r"control|bad value"):
            sim.validated(bad)


class Wire:
    """Stands in for the socket: keeps what the simulator sends."""

    def __init__(self):
        self.sent = []

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        pass


def test_commands_without_a_line_end_are_split_and_answered():
    scooter = sim.Simulator(IMEI, ("127.0.0.1", 1))
    scooter.sock = wire = Wire()
    scooter.state.update(power=True)

    scooter.feed(b"\x06$RCAN,185$RCAN,280", idle=False)  # how the server polls the CAN bus
    assert [reply[:10] for reply in wire.sent] == [b"$RCAN,185,"]  # the second may not be complete
    scooter.feed(b"", idle=True)
    scooter.feed(b"$PW", idle=False)
    scooter.feed(b"ON,0\r\n$NOPE\r\n", idle=False)

    assert wire.sent[1] == b"$RCAN,280,8,38,00,00,00,00,00,00,00,OK\r\n"  # CITY, stand down
    assert wire.sent[2] == b"$PWON,OK\r\n"
    assert wire.sent[3][:1] == b"Z"  # the report of the power-off
    assert wire.sent[4] == b"$NOPE,ER\r\n"
    assert scooter.state["power"] is False
    assert sim.rcan(scooter.state, "185") == "$RCAN,ER"  # the CAN bus sleeps with the scooter


def wait_for(condition, what, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


@pytest.fixture
def start():
    """start(imei, **tcp_settings): a real TCP server and a simulator that logs in to it.

    Returns the simulator and the values the server published, kept up to date.
    """
    running = []

    def start(imei, **tcp_settings):
        configuration = {
            "serverPORT": 0,
            "bridgeMode": False,
            "silenceHOST": "",
            "silencePORT": 0,
            "SaveToDB": False,
            "keepAliveInterval": 0,
            "BMScellVoltage_pooling_interval": 30,
            **tcp_settings,
        }
        server = SilenceServerService(configuration, imei)
        server.start()
        values: dict = {}

        def listener(scooter_status):  # the parser reuses one dict: copy the values now
            values.update({key: entry["value"] for key, entry in scooter_status.items()})

        pub.subscribe(listener, scooter_topic(TOPIC_SCOOTER_STATUS, imei))
        scooter = sim.Simulator(imei, ("127.0.0.1", server._server_socket.getsockname()[1]), 60)
        thread = threading.Thread(target=scooter.run, daemon=True)
        thread.start()
        running.append((scooter, thread, server, listener))  # pubsub only holds a weak reference
        return scooter, values

    yield start
    for scooter, thread, server, _ in running:
        scooter.stopping.set()
        thread.join(5)
        with scooter.lock:
            scooter.drop("test over")
        server.stop()
        server.join(5)


def command(imei, code):
    pub.sendMessage(scooter_topic(TOPIC_COMMAND_RECEIVED, imei), command=code, payload="PRESS")


def test_a_session_with_the_real_server(start):
    scooter, values = start(IMEI)

    # Login: the first report carries the VIN and is acknowledged.
    wait_for(lambda: values.get("VIN") == FAKE_VIN.decode(), "the VIN")
    wait_for(lambda: scooter.snapshot()["counters"]["acknowledged"] == 1, "the first ACK")
    assert values["status"] == sim.OFF

    # Commands from MQTT reach the scooter, and its answers do not upset the server.
    command(IMEI, "TURN_ON_SCOOTER")
    wait_for(lambda: values["status"] == sim.IGNITION, "the scooter to turn on")
    command(IMEI, "OPEN_SEAT")
    wait_for(lambda: scooter.snapshot()["state"]["seat_open"], "the seat to open")
    command(IMEI, "BEEP_FLASH")
    wait_for(lambda: scooter.snapshot()["state"]["beeping"], "the horn")

    # While the scooter is on the server polls the CAN bus; $STMS answers the SYNC command.
    wait_for(lambda: values.get("motorRPM") == 0, "the last CAN answer")
    assert (values["Cell1Voltage"], values["Cell14Voltage"]) == (3971, 3972)
    assert (values["driveMode"], values["sidestandDown"], values["busVoltage"]) == ("CITY", 1, 55.6)
    with scooter.lock:
        scooter.state["soc"] = 60.0  # no report: only the $STMS answer can carry it
    command(IMEI, "SYNC")
    wait_for(lambda: values["batterySOC"] == 60, "the $STMS snapshot")

    # Riding: the report is live, not a bundle.
    scooter.handle({"speed": 50, "heading": 90})
    wait_for(lambda: values["status"] == sim.MOVING, "the ride")
    assert (values["speed"], values["heading"]) == (50, 90)
    wait_for(lambda: scooter.snapshot()["counters"]["waiting"] == 0, "the ACK of the ride report")

    # The link drops: reports wait, then go out as one bundle that the server accepts.
    scooter.handle({"action": "disconnect"})
    scooter.handle({"action": "report"})
    scooter.handle({"action": "report"})
    assert scooter.snapshot()["counters"]["waiting"] == 2
    scooter.handle({"action": "connect"})
    wait_for(lambda: scooter.snapshot()["link"] == "online", "the new login")
    wait_for(lambda: scooter.snapshot()["counters"]["waiting"] == 0, "the bundle to be delivered")
    assert any("2 stored" in entry[3] for entry in scooter.snapshot()["log"])

    command(IMEI, "TURN_OFF_SCOOTER")
    wait_for(lambda: values["status"] == sim.OFF, "the scooter to turn off")
    assert scooter.snapshot()["link"] == "online"


def test_a_wrong_imei_is_not_logged_in(start):
    scooter, _ = start("860000000000043")
    stranger = sim.Simulator("860000000000099", scooter.server)
    stranger.login()
    assert stranger.link == "offline"
    assert "IMEI_List" in stranger.log[-1][3]


def test_bridge_mode_relays_both_ways(start):
    """The default mode: the Silence cloud, here a stand-in, acknowledges and commands."""
    heard = []

    def cloud(listening):
        connection, _ = listening.accept()
        with connection, contextlib.suppress(OSError):  # the server hangs up at the end
            while data := connection.recv(4096):
                heard.append(data)
                # Acknowledge everything; once logged in, ask the scooter to turn on.
                connection.sendall(b"\x06" + (b"$PWON,4\r\n" if len(heard) == 2 else b""))

    with socket.create_server(("127.0.0.1", 0)) as listening:
        threading.Thread(target=cloud, args=(listening,), daemon=True).start()
        scooter, values = start(
            "860000000000044",
            bridgeMode=True,
            silenceHOST="127.0.0.1",
            silencePORT=listening.getsockname()[1],
        )

        # Well under the 10 s it took when the login ACK of the cloud was relayed late.
        wait_for(lambda: values.get("status") == sim.IGNITION, "the cloud's command", timeout=5)
        wait_for(
            lambda: any(b"$PWON,OK" in data for data in heard), "the answer to reach the cloud"
        )
        assert heard[0] == b"$ASTRA;AT400;860000000000044;;7.0.61.35;Z;0\r\n"
        assert scooter.snapshot()["counters"]["acknowledged"] >= 1  # the cloud's ACK came back


class Cloud:
    """Stands in for the Silence cloud on a fixed port, and can go away and come back."""

    def __init__(self):
        # Bound, not listening: connections are refused and the port stays taken. A port that
        # is only free can go to the server under test, which then bridges to itself.
        self.listening = socket.socket()
        self.listening.bind(("127.0.0.1", 0))
        self.port = self.listening.getsockname()[1]
        self.heard = []  # one list of frames per connection
        self.acknowledges = lambda data: True
        self.connections = []

    def start(self):
        self.listening.close()
        self.listening = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self.accept, args=(self.listening,), daemon=True).start()

    def accept(self, listening):
        with contextlib.suppress(OSError):  # stop() closes the socket
            while True:
                connection, _ = listening.accept()
                self.connections.append(connection)
                self.heard.append([])
                threading.Thread(
                    target=self.serve, args=(connection, self.heard[-1]), daemon=True
                ).start()

    def serve(self, connection, heard):
        with contextlib.suppress(OSError):
            while data := connection.recv(4096):
                heard.append(data)
                if self.acknowledges(data):
                    connection.sendall(b"\x06")

    def stop(self):
        # shutdown() wakes up the threads that wait on these sockets; close() alone does not.
        for sock in [self.listening, *self.connections]:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()
        self.connections.clear()


@pytest.fixture
def cloud():
    cloud = Cloud()
    yield cloud
    cloud.stop()


def bridge(start, imei, cloud):
    return start(imei, bridgeMode=True, silenceHOST="127.0.0.1", silencePORT=cloud.port)


def delivered(scooter):
    return scooter.snapshot()["counters"]["waiting"] == 0


def test_bridge_mode_works_while_the_cloud_is_down(start, cloud):
    scooter, values = bridge(start, "860000000000045", cloud)  # nobody listens on that port

    wait_for(lambda: values.get("VIN") == FAKE_VIN.decode(), "the first report")
    command("860000000000045", "TURN_ON_SCOOTER")
    wait_for(lambda: values["status"] == sim.IGNITION, "the command from MQTT")
    scooter.handle({"speed": 50})
    wait_for(lambda: values["status"] == sim.MOVING, "the ride")
    wait_for(lambda: delivered(scooter), "the ACK of every report")


def test_bridge_mode_survives_a_cloud_that_goes_away(monkeypatch, start, cloud):
    monkeypatch.setattr(server_module, "CLOUD_RETRY_SECONDS", 0.5)
    cloud.start()
    scooter, values = bridge(start, "860000000000046", cloud)
    wait_for(lambda: cloud.heard and len(cloud.heard[0]) >= 2, "a report in the cloud")
    wait_for(lambda: delivered(scooter), "the ACK of the cloud")

    # A report that the cloud takes and never acknowledges, then the cloud is gone.
    cloud.acknowledges = lambda data: False
    scooter.handle({"speed": 30})
    wait_for(lambda: values.get("speed") == 30, "the report at home")
    cloud.stop()
    wait_for(lambda: delivered(scooter), "the ACK of the server instead")
    scooter.handle({"speed": 40})
    wait_for(lambda: values["speed"] == 40, "a report without the cloud")
    wait_for(lambda: delivered(scooter), "its ACK")

    # Back again: the server logs in for the scooter, whose own session never ended.
    cloud.acknowledges = lambda data: True
    cloud.start()
    wait_for(lambda: len(cloud.heard) == 2 and cloud.heard[1], "the new login in the cloud")
    assert cloud.heard[1][0].startswith(b"$ASTRA;AT400;860000000000046;")
    scooter.handle({"speed": 50})
    wait_for(lambda: any(data[:1] == b"Z" for data in cloud.heard[1]), "reports in the cloud")
    wait_for(lambda: delivered(scooter), "the ACK of the cloud again")
    assert sum(entry[3] == "Logged in" for entry in scooter.snapshot()["log"]) == 1


@pytest.mark.parametrize("login_works", [False, True])
def test_bridge_mode_gives_up_on_a_silent_cloud(monkeypatch, start, cloud, login_works):
    monkeypatch.setattr(server_module, "CLOUD_TIMEOUT", 0.3)
    monkeypatch.setattr(server_module, "CLOUD_SILENCE_SECONDS", 0.3)
    cloud.acknowledges = lambda data: login_works and data.startswith(b"$ASTRA")
    cloud.start()
    scooter, values = bridge(start, f"86000000000005{int(login_works)}", cloud)

    wait_for(lambda: values.get("VIN") == FAKE_VIN.decode(), "the first report")
    wait_for(lambda: delivered(scooter), "the ACK of the server")
    assert scooter.snapshot()["link"] == "online"


@pytest.fixture
def page():
    sim.Page.simulator = scooter = sim.Simulator(IMEI, ("127.0.0.1", 1))
    with ThreadingHTTPServer(("127.0.0.1", 0), sim.Page) as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()

        def request(method, path, body=None, content_type="application/json"):
            connection = http.client.HTTPConnection("127.0.0.1", web.server_port, timeout=5)
            connection.request(method, path, body, {"Content-Type": content_type} if body else {})
            response = connection.getresponse()
            return response.status, response.read()

        yield scooter, request
        web.shutdown()


def test_the_page_drives_the_scooter(page):
    scooter, request = page

    status, body = request("GET", "/")
    assert status == 200
    assert b"<title>Scooter simulator</title>" in body
    assert json.loads(request("GET", "/api")[1])["state"]["status_name"] == "Off"

    status, body = request("POST", "/api", json.dumps({"speed": 30}))
    assert status == 200
    assert json.loads(body)["state"]["status_name"] == "Moving"
    assert scooter.state["sidestand"] is False  # riding lifts the stand

    assert request("POST", "/api", json.dumps({"speed": "fast"}))[0] == 400
    assert request("POST", "/api", json.dumps({"action": "explode"}))[0] == 400
    assert request("POST", "/api", "[]")[0] == 400
    # A form on another website cannot send JSON: it must not be able to drive the scooter.
    assert request("POST", "/api", '{"speed": 99}', "text/plain")[0] == 400
    assert request("GET", "/etc/passwd")[0] == 404
    assert scooter.state["speed"] == 30

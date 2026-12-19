"""Unit tests for the audit fixes in services/.

These tests validate:
- CommandService logs no longer reference an undefined `imei` name
  (NameError killed the scooter socket thread on every command from HA)
- SilenceServerService._telegramReceiver treats recv() == b'' as EOF
  instead of busy-looping at 100% CPU on a half-closed socket
- MQTTService.start() no longer raises when the broker is unreachable
  (paho connect_async + loop retries in the background instead)

No network, no broker: sockets are faked, MQTT connects asynchronously.
"""

import socket
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import services.SilenceServerService as sss
from helpers.messageParser import MessageParser
from services.CommandService import CommandService
from services.MQTTService import MQTTService
from services.SilenceServerService import SilenceServerService

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeSocket:
    """Scripted socket: recv() returns/raises each item once, then b'' (EOF).

    Fails the test if recv() is called an absurd number of times, which is
    exactly what the pre-fix busy-loop did on a closed socket.
    """

    def __init__(self, script, max_recv_calls=500):
        self.script = list(script)
        self.recv_calls = 0
        self.max_recv_calls = max_recv_calls

    def settimeout(self, timeout):
        pass

    def recv(self, bufsize):
        self.recv_calls += 1
        if self.recv_calls > self.max_recv_calls:
            raise AssertionError("busy-loop detected: recv() called too many times")
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        return b""


def _receive(fake_socket, first_frame=True, receiver="A"):
    # _telegramReceiver only needs the IMEI from `self`
    return SilenceServerService._telegramReceiver(
        SimpleNamespace(IMEI="868000000000000"), fake_socket, 0.2, 0.2, receiver, first_frame
    )


COMMAND_CONFIG = {"command": "$POLL\r\n", "maxretry": 3, "timeout": 60}


@pytest.fixture
def command_service():
    """CommandService with a minimal commands definition, no thread started."""
    service = CommandService({}, "868000000000000")
    service.commands_definition = {"POLL": COMMAND_CONFIG}
    return service


# ---------------------------------------------------------------------------
# Bug 2: _telegramReceiver EOF handling (busy-loop on disconnect)
# ---------------------------------------------------------------------------


def test_telegram_receiver_eof_on_idle_socket_flags_crash():
    # Peer closed the connection: recv() returns b'' immediately.
    # Pre-fix this returned crashedFlag=0 and the caller spun forever.
    messages, crashed = _receive(FakeSocket([]))
    assert crashed == 1
    assert messages == []


def test_telegram_receiver_eof_mid_frame_does_not_busy_loop():
    # FIN in the middle of an Astra frame: the inner recv() loop must
    # detect b'' instead of re-checking the same bytes forever.
    _messages, crashed = _receive(FakeSocket([b"$", b"G", b"P"]))
    assert crashed == 1


def test_telegram_receiver_eof_mid_frame_Z_protocol():
    # Z frame announcing 10 bytes but connection dies after 4.
    _messages, crashed = _receive(FakeSocket([b"Z", b"\x00", b"\x0a", b"\x01"]))
    assert crashed == 1


def test_telegram_receiver_connection_reset_flags_crash():
    # RST mid-communication: must be a crash (1), not "no data" (0),
    # otherwise the caller loops calling recv() on a dead socket.
    _messages, crashed = _receive(FakeSocket([ConnectionResetError(104, "reset")]))
    assert crashed == 1


def test_telegram_receiver_timeout_still_returns_no_crash():
    # A plain timeout is the normal "nothing to read" case: flag stays 0.
    messages, crashed = _receive(FakeSocket([TimeoutError()]))
    assert crashed == 0
    assert messages == []


def test_telegram_receiver_complete_frame_then_eof():
    # A full Astra frame is delivered, then EOF is reported on the next read.
    frame = [b"$", b"A", b"\r", b"\n"]
    messages, crashed = _receive(FakeSocket(frame))
    assert crashed == 1
    assert len(messages) == 1
    assert messages[0]["protocol"] == "Astra"
    assert bytes(messages[0]["data"]) == b"$A\r\n"


def test_telegram_receiver_partial_frame_from_scooter_is_dropped():
    # NEW behaviour: a truncated Astra frame (GSM cut / flaky CAN bus) is
    # never delivered to the parser — misaligned split() used to produce
    # absurd values (odo=980M). A round with ONLY garbage closes the socket.
    messages, crashed = _receive(FakeSocket([b"$", b"A", TimeoutError()]))
    assert crashed == 1
    assert len(messages) == 0


def test_telegram_receiver_partial_frame_from_silence_bridge_kept():
    # Legacy behaviour preserved on the Silence-official side (bridge mode).
    messages, crashed = _receive(FakeSocket([b"$", b"A", TimeoutError()]), receiver="S")
    assert crashed == 0
    assert len(messages) == 1
    assert bytes(messages[0]["data"]) == b"$A"


def test_telegram_receiver_scanner_junk_dropped_and_connection_closed():
    # Internet scanners hitting the exposed port send HTTP bytes; they must
    # never reach the parser/DB and the connection must be closed at once.
    junk = [bytes([c]) for c in b"GET / HTTP/1.1"] + [TimeoutError()]
    messages, crashed = _receive(FakeSocket(junk))
    assert crashed == 1
    assert len(messages) == 0


def test_telegram_receiver_valid_frame_then_junk_keeps_connection():
    # A round that contains at least one VALID frame keeps the connection
    # alive even if trailing garbage is dropped (flaky scooter mid-ride).
    seq = (
        [bytes([c]) for c in b"$RCAN,ER" + b"\r" + b"\n"]
        + [bytes([c]) for c in b"GARBAGE"]
        + [TimeoutError()]
    )
    messages, crashed = _receive(FakeSocket(seq))
    assert crashed == 0
    assert len(messages) == 1
    assert bytes(messages[0]["data"]) == b"$RCAN,ER" + b"\r" + b"\n"


# ---------------------------------------------------------------------------
# Bug 1: CommandService NameError on undefined `imei`
# ---------------------------------------------------------------------------


def test_command_received_queues_without_nameerror(command_service):
    # Pre-fix the log f-string raised NameError, swallowed and re-raised
    # as "Command not configurated" for every valid command.
    command_service.command_received("POLL", "")
    assert command_service.command_queue.qsize() == 1


def test_command_executed_without_nameerror(command_service):
    command_service.command_received("POLL", "")
    command = command_service.get_next_command()
    # Pre-fix this raised NameError in the scooter socket thread.
    command_service.command_executed(command, b"Ok")
    assert command_service.command_queue.qsize() == 0


def test_command_failed_requeues_for_retry(command_service):
    command_service.command_received("POLL", "")
    command = command_service.get_next_command()
    command_service.command_failed(command)
    # maxretry=3, first failure: command must be back in the queue.
    assert command_service.command_queue.qsize() == 1


def test_command_failed_retry_limit_without_nameerror(command_service):
    command_service.commands_definition = {
        "POLL": {"command": "$POLL\r\n", "maxretry": 1, "timeout": 60}
    }
    command_service.command_received("POLL", "")
    command = command_service.get_next_command()
    command_service.command_failed(command)
    # maxretry=1: retry limit reached, not requeued.
    assert command_service.command_queue.qsize() == 0


def test_get_next_command_skips_expired_command(command_service):
    command_service.command_received("POLL", "")
    command_service.command_queue.queue[0].TSInserted = time.time() - 999
    # An expired command used to be sent anyway, then task_done() raised.
    assert command_service.get_next_command() is None
    assert command_service.command_queue.unfinished_tasks == 0


def test_cleanup_queue_timeout_without_nameerror(command_service):
    command_service.command_received("POLL", "")
    command_service.command_queue.queue[0].TSInserted = time.time() - 999
    command_service.cleanup_queue()
    assert command_service.command_queue.qsize() == 0


# ---------------------------------------------------------------------------
# Bug 3: MQTTService must not die when the broker is unreachable
# ---------------------------------------------------------------------------


def test_mqtt_start_does_not_raise_with_broker_down():
    configuration = {
        "MQTTbroker": "127.0.0.1",
        "MQTTport": 1,  # nothing listens here
        "MQTTuser": "user",
        "MQTTpass": "pass",
        "TopicPrefix": "silence-scooter",
    }
    service = MQTTService(configuration, "868000000000000")
    try:
        # Pre-fix a synchronous connect() raised and the caller left the
        # server as a zombie (TCP ACKs, no MQTT publish, no retry).
        service.start()
        assert service.client.on_connect_fail is not None
        assert service.client.on_disconnect is not None
    finally:
        service.stop()


# ---------------------------------------------------------------------------
# Several scooters: each one only sees its own commands and status
# ---------------------------------------------------------------------------

MQTT_CONFIG = {
    "MQTTbroker": "127.0.0.1",
    "MQTTport": 1,  # nothing listens here
    "MQTTuser": "",
    "MQTTpass": "",
    "TopicPrefix": "silence-scooter",
}


def test_scooters_do_not_receive_each_others_commands_or_status(monkeypatch):
    a, b = "860000000000001", "860000000000002"
    commands = {imei: CommandService({}, imei) for imei in (a, b)}
    mqtt = {imei: MQTTService(MQTT_CONFIG, imei) for imei in (a, b)}
    published = {a: [], b: []}
    for imei in (a, b):
        commands[imei].start()
        monkeypatch.setattr(
            mqtt[imei], "publish", lambda topic, *_, imei=imei, **__: published[imei].append(topic)
        )
        mqtt[imei].start()
    try:
        command = SimpleNamespace(
            topic=f"silence-scooter/{a}/command/POLL", payload=b"", retain=False
        )
        mqtt[a].on_message(None, None, command)
        frame = bytearray(94)
        frame[0], frame[2], frame[3], frame[82] = 0x5A, 94, 1, 4
        MessageParser(a).parse_message_from_scooter_protocol_Z(bytes(frame))

        assert commands[a].command_queue.qsize() == 1
        assert commands[b].command_queue.qsize() == 0
        assert published[a]
        assert published[b] == []
    finally:
        for service in (*commands.values(), *mqtt.values()):
            service.stop()


# ---------------------------------------------------------------------------
# TCP server lifecycle and limits
# ---------------------------------------------------------------------------

SERVER_CONFIG = {
    "silenceHOST": "",
    "silencePORT": 0,
    "bridgeMode": False,
    "SaveToDB": False,
    "keepAliveInterval": 0,
    "BMScellVoltage_pooling_interval": 0,
}


def test_server_stops_cleanly():
    server = SilenceServerService({**SERVER_CONFIG, "serverPORT": 0}, "860000000000003")
    server.start()
    server.stop()  # used to raise AttributeError without SaveToDB
    server.join(timeout=5)
    assert not server.is_alive()


def test_busy_port_fails_at_startup():
    with socket.create_server(("", 0)) as busy:
        port = busy.getsockname()[1]
        server = SilenceServerService({**SERVER_CONFIG, "serverPORT": port}, "860000000000004")
        with pytest.raises(OSError, match="Address already in use"):
            server.start()
    server.commandService.stop()


def test_telegram_receiver_drops_endless_text_frame():
    fake = FakeSocket([b"$"] + [b"A"] * 2000, max_recv_calls=5000)
    _messages, crashed = _receive(fake)
    assert crashed == 1
    assert fake.recv_calls == sss.MAX_TEXT_FRAME_BYTES + 1


def test_telegram_receiver_rejects_z_frame_with_impossible_length():
    # A declared length below the header size can never be reached.
    fake = FakeSocket([b"Z", b"\x00", b"\x00"] + [b"\x00"] * 100)
    _messages, crashed = _receive(fake)
    assert crashed == 1
    assert fake.recv_calls == 3


def test_telegram_receiver_gives_up_on_frames_that_drip_forever(monkeypatch):
    monkeypatch.setattr(sss, "MAX_FRAME_SECONDS", -1)
    fake = FakeSocket([b"$", b"A", b"B", b"C"])
    _messages, crashed = _receive(fake)
    assert crashed == 1
    assert fake.recv_calls == 2


# ---------------------------------------------------------------------------
# MQTT: availability, retained state, TLS
# ---------------------------------------------------------------------------


@pytest.fixture
def mqtt_service():
    service = MQTTService({**MQTT_CONFIG, "MQTTuser": "user"}, "860000000000005")
    service.client = MagicMock()
    return service


def test_mqtt_announces_availability_and_its_last_will(mqtt_service):
    mqtt_service.start()
    topic = "silence-scooter/860000000000005/availability"
    mqtt_service.client.will_set.assert_called_once_with(topic, "offline", qos=1, retain=True)
    mqtt_service.client.tls_set.assert_not_called()

    mqtt_service.on_connect(
        mqtt_service.client, None, None, SimpleNamespace(is_failure=False), None
    )
    mqtt_service.client.publish.assert_called_with(topic, "online", qos=1, retain=True)

    mqtt_service.client.is_connected.return_value = True
    mqtt_service.stop()
    mqtt_service.client.publish.assert_called_with(topic, "offline", qos=1, retain=True)
    mqtt_service.client.disconnect.assert_called_once()


def test_mqtt_uses_tls_when_configured():
    service = MQTTService({**MQTT_CONFIG, "TLS": True, "CACerts": "/ca.pem"}, "860000000000006")
    service.client = MagicMock()
    service.start()
    service.client.tls_set.assert_called_once_with(ca_certs="/ca.pem")


def test_mqtt_status_is_retained(mqtt_service):
    mqtt_service.publish_scooter_status({"odo": {"value": 12499.0, "MQTT_topic": "odo"}})
    mqtt_service.client.publish.assert_any_call(
        "silence-scooter/860000000000005/status/odo", 12499.0, qos=0, retain=True
    )


def test_mqtt_ignores_retained_commands(mqtt_service, monkeypatch):
    received = []
    monkeypatch.setattr(
        "services.MQTTService.pub.sendMessage", lambda *a, **kw: received.append(kw)
    )
    topic = "silence-scooter/860000000000005/command/TURN_ON_SCOOTER"
    mqtt_service.on_message(None, None, SimpleNamespace(topic=topic, payload=b"", retain=True))
    assert received == []
    mqtt_service.on_message(None, None, SimpleNamespace(topic=topic, payload=b"", retain=False))
    assert received == [{"command": "TURN_ON_SCOOTER", "payload": ""}]

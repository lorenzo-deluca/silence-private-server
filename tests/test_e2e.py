"""End to end: a fake scooter replays a real capture to the server, a real broker in between.

Needs an MQTT broker without authentication, for example:

    docker run -d -p 1883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
    MQTT_TEST_BROKER=127.0.0.1:1883 pytest -m e2e
"""

import importlib
import json
import logging
import os
import socket
import threading
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest

BROKER = os.environ.get("MQTT_TEST_BROKER", "")
pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not BROKER, reason="set MQTT_TEST_BROKER=host:port to run"),
]

IMEI = "860000000000000"
CAPTURE = json.loads((Path(__file__).parent / "fixtures" / "test_garage.json").read_text())


class Subscriber:
    """Collects the last payload of every topic under a prefix."""

    def __init__(self, host, port, prefix):
        self.messages = {}
        self.changed = threading.Condition()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_message = self.on_message
        self.client.connect(host, port)
        self.client.subscribe(f"{prefix}/#")
        self.client.loop_start()

    def on_message(self, client, userdata, message):
        with self.changed:
            self.messages[message.topic] = message.payload.decode()
            self.changed.notify_all()

    def wait_for(self, topic, predicate=lambda payload: True, timeout=10):
        with self.changed:
            ok = self.changed.wait_for(
                lambda: topic in self.messages and predicate(self.messages[topic]), timeout
            )
        assert ok, f"{topic}: {self.messages.get(topic)!r}"
        return self.messages[topic]


@pytest.fixture
def server():
    host, port = BROKER.split(":")
    prefix = f"e2e-{uuid.uuid4().hex[:8]}"
    configuration = json.loads(
        (Path(__file__).parent.parent / "configuration.template.json").read_text()
    )
    configuration["TCPServer"].update(
        BasePort=0, bridgeMode=False, keepAliveInterval=0, BMScellVoltage_pooling_interval=0
    )
    configuration["MQTT"].update(MQTTbroker=host, MQTTport=int(port), TopicPrefix=prefix)
    main = importlib.import_module("silence-server")
    subscriber = Subscriber(host, int(port), prefix)
    tcp, mqtt_service = main.start_services_for_imei(
        configuration, IMEI, 0, logging.getLogger(__name__)
    )
    base = f"{prefix}/{IMEI}"
    subscriber.wait_for(f"{base}/availability", lambda payload: payload == "online")
    yield tcp._server_socket.getsockname()[1], subscriber, base
    tcp.stop()
    mqtt_service.stop()
    subscriber.wait_for(f"{base}/availability", lambda payload: payload == "offline")
    subscriber.client.loop_stop()


def read_until(scooter, wanted, timeout=10):
    received = b""
    deadline = time.monotonic() + timeout
    while wanted not in received:
        scooter.settimeout(max(deadline - time.monotonic(), 0.01))
        received += scooter.recv(64)
    return received


def test_capture_replay_reaches_mqtt_and_commands_reach_the_scooter(server):
    port, subscriber, base = server
    packets = [bytes.fromhex(p["hex"]) for p in CAPTURE["packets"]]
    last = CAPTURE["packets"][-1]["expected"][0]

    with socket.create_connection(("127.0.0.1", port), timeout=10) as scooter:
        scooter.sendall(f"$ASTRA;AT400;{IMEI};;{CAPTURE['firmware']};Z;0\r\n".encode())
        assert scooter.recv(1) == b"\x06"  # login accepted

        scooter.sendall(b"".join(packets))
        acks = b""
        while len(acks) < len(packets):
            acks += scooter.recv(len(packets) - len(acks))
        assert acks == b"\x06" * len(packets)

        subscriber.wait_for(f"{base}/status/odo", lambda v: float(v) == last["odo"])
        soc = float(subscriber.wait_for(f"{base}/status/SOCbatteria"))
        assert soc == pytest.approx(last["batterySOC"], abs=1)

        subscriber.client.publish(f"{base}/command/TURN_ON_SCOOTER", "PRESS")
        read_until(scooter, b"$PWON,4\r\n")
        result = subscriber.wait_for(f"{base}/command/TURN_ON_SCOOTER/result")
        assert "Ok" in result

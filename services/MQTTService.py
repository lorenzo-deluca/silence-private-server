import logging
import time

import paho.mqtt.client as mqtt
from pubsub import pub

from helpers.constants import (
    LOGGER_NAME,
    MQTT_AVAILABILITY,
    MQTT_COMMAND,
    MQTT_RESULT,
    MQTT_STATUS,
    TOPIC_COMMAND_RECEIVED,
    TOPIC_COMMAND_RESULT,
    TOPIC_SCOOTER_STATUS,
    scooter_topic,
)
from helpers.ha_discovery import discovery_message

log = logging.getLogger(LOGGER_NAME)


class MQTTService:
    def __init__(self, configuration, imei):
        self.broker = configuration["MQTTbroker"]
        self.port = configuration["MQTTport"]
        self.username = configuration["MQTTuser"]
        self.password = configuration["MQTTpass"]
        self.tls = configuration.get("TLS", False)
        self.ca_certs = configuration.get("CACerts")  # None: the system's certificate authorities
        # Opt-in: users of the YAML package or of another integration would get duplicates.
        self.discovery = configuration.get("HomeAssistantDiscovery", False)
        self.discovery_prefix = configuration.get("DiscoveryPrefix", "homeassistant")
        self.prefix = configuration["TopicPrefix"] + "/" + imei
        self.imei = imei
        self.availability_topic = self.build_topic(MQTT_AVAILABILITY)

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

        self.last_status = {}
        log.debug(f"MQTT Service initialized for IMEI: {self.imei}")

    def build_topic(self, topic):
        return f"{self.prefix}/{topic}"

    def disconnect(self):
        self.client.disconnect()

    def publish(self, topic, value, retain=False, qos=0):
        log.debug(f"Publishing on topic [{topic}] value: {value}")
        return self.client.publish(topic, value, qos=qos, retain=retain)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        log.info(f"Connected to broker: {reason_code}")
        if reason_code.is_failure:
            return
        client.subscribe(f"{self.build_topic(MQTT_COMMAND)}/+")
        self.publish(self.availability_topic, "online", retain=True, qos=1)
        if self.discovery:
            topic, payload = discovery_message(self.discovery_prefix, self.prefix, self.imei)
            self.publish(topic, payload, retain=True, qos=1)

    def on_connect_fail(self, client, userdata):
        log.warning(
            f"Connection to MQTT broker {self.broker}:{self.port} failed, retrying... (IMEI: {self.imei})"
        )

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.warning(
                f"Unexpected disconnect from MQTT broker ({reason_code}), reconnecting... (IMEI: {self.imei})"
            )

    def on_message(self, client, userdata, message):
        log.debug(f"Received message '{message.payload.decode()}' on topic '{message.topic}'")
        if message.retain:
            # A retained command would run again at every reconnection (think TURN_ON_SCOOTER).
            log.warning(f"Ignoring retained command on {message.topic}")
            return

        cmd = message.topic.replace(self.build_topic(MQTT_COMMAND) + "/", "")
        if len(cmd) > 0:
            try:
                pub.sendMessage(
                    scooter_topic(TOPIC_COMMAND_RECEIVED, self.imei),
                    command=cmd,
                    payload=message.payload.decode(),
                )
            except Exception:
                log.error(f"Invalid command received: {cmd}")
                self.publish(
                    f"{self.build_topic(MQTT_COMMAND)}/{cmd}/{MQTT_RESULT}",
                    f"Invalid command {cmd}",
                )
                return

    def start(self):

        log.info(f"Start MQTT Service for IMEI: {self.imei}")
        try:
            if self.username:
                self.client.username_pw_set(self.username, self.password)
            if self.tls:
                self.client.tls_set(ca_certs=self.ca_certs)
            # The broker publishes "offline" for us if the connection drops.
            self.client.will_set(self.availability_topic, "offline", qos=1, retain=True)
            self.client.on_connect = self.on_connect
            self.client.on_connect_fail = self.on_connect_fail
            self.client.on_disconnect = self.on_disconnect
            self.client.on_message = self.on_message

            # Async connect + paho network loop: retries automatically with
            # backoff if the broker is down at startup or drops later,
            # so the server never becomes a zombie that ACKs but never publishes
            self.client.reconnect_delay_set(min_delay=5, max_delay=60)
            self.client.connect_async(self.broker, self.port, 60)

            pub.subscribe(
                self.publish_scooter_status, scooter_topic(TOPIC_SCOOTER_STATUS, self.imei)
            )
            pub.subscribe(self.command_result, scooter_topic(TOPIC_COMMAND_RESULT, self.imei))

            self.client.loop_start()

        except Exception as ex:
            log.exception("Exception in MQTTService start")
            raise Exception("Exception in MQTTService start") from ex

    def stop(self):
        log.info(f"Stopping MQTT Service for IMEI: {self.imei}")
        if self.client.is_connected():
            self.publish(self.availability_topic, "offline", retain=True, qos=1).wait_for_publish(2)
            self.client.disconnect()
        self.client.loop_stop()

    def command_result(self, command, result):
        log.debug(f"Command {command} result {result}")
        self.publish(f"{self.build_topic(MQTT_COMMAND)}/{command}/{MQTT_RESULT}", result)

    def publish_scooter_status(self, scooter_status):
        log.debug(f"Publishing scooter status: {scooter_status} for IMEI: {self.imei}")

        for parameter in scooter_status:
            try:
                if scooter_status[parameter]["value"] is not None:
                    MQTT_topic = scooter_status[parameter]["MQTT_topic"]
                    value = scooter_status[parameter]["value"]
                    self.publish(
                        f"{self.build_topic(MQTT_STATUS)}/{MQTT_topic}", value, retain=True
                    )
            except Exception:
                log.exception(f"Exception in publishing parameter {parameter}")

        self.last_status = scooter_status
        self.lastMessageTime = time.time()
        self.publish(
            f"{self.build_topic(MQTT_STATUS)}/last-update", self.lastMessageTime, retain=True
        )

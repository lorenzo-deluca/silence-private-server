# constant.py
import os

LOGGER_NAME = "Silence-Server-Logger"

# Set from the git tag when the image is built (see Dockerfile and release workflow).
VERSION = os.environ.get("SILENCE_SERVER_VERSION", "dev")

# internal pub/sub topics
TOPIC_SOCKET = "socket"
TOPIC_SCOOTER_STATUS = "scooter_status"
TOPIC_COMMAND_RECEIVED = "command_received"
TOPIC_COMMAND_RESULT = "command_result"


def scooter_topic(topic: str, imei: str) -> str:
    """Internal topic of one scooter: services of different IMEIs must not hear each other."""
    return f"{topic}_{imei}"


# defaults MQTT topics
MQTT_STATUS = "status"
MQTT_COMMAND = "command"
MQTT_RESULT = "result"
MQTT_AVAILABILITY = "availability"

# RAW_COMMAND
RAW_COMMAND_CODE = "RAW_COMMAND"

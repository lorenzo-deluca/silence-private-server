import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from helpers.ha_discovery import BINARY_SENSORS, BUTTONS, SENSORS, discovery_message
from services.MQTTService import MQTTService

ROOT = Path(__file__).parent.parent
STATUS_KEYS = json.loads((ROOT / "scooter_status_definition.json").read_text())
COMMANDS = json.loads((ROOT / "helpers" / "commands_definition.json").read_text())


def test_entities_point_at_published_status_keys_and_existing_commands():
    assert set(SENSORS) | set(BINARY_SENSORS) <= set(STATUS_KEYS)
    assert set(BUTTONS) <= set(COMMANDS)


def test_discovery_message_describes_one_device():
    topic, payload = discovery_message(
        "homeassistant", "home/silence/860000000000009", "860000000000009"
    )
    config = json.loads(payload)

    assert topic == "homeassistant/device/silence_860000000000009/config"
    assert config["availability_topic"] == "home/silence/860000000000009/availability"
    battery = config["components"]["batterySOC"]
    assert battery["state_topic"] == "home/silence/860000000000009/status/SOCbatteria"
    assert battery["unit_of_measurement"] == "%"
    assert config["components"]["OPEN_SEAT"]["command_topic"] == (
        "home/silence/860000000000009/command/OPEN_SEAT"
    )
    unique_ids = [c["unique_id"] for c in config["components"].values()]
    assert len(unique_ids) == len(set(unique_ids))


def connect(configuration):
    base = {"MQTTbroker": "", "MQTTport": 1, "MQTTuser": "", "MQTTpass": "", "TopicPrefix": "p"}
    service = MQTTService({**base, **configuration}, "860000000000009")
    service.client = MagicMock()
    service.on_connect(service.client, None, None, SimpleNamespace(is_failure=False), None)
    return [call.args[0] for call in service.client.publish.call_args_list]


def test_discovery_is_published_on_connect_only_when_enabled():
    assert "homeassistant/device/silence_860000000000009/config" not in connect({})
    assert "ha/device/silence_860000000000009/config" in connect(
        {"HomeAssistantDiscovery": True, "DiscoveryPrefix": "ha"}
    )

import json
import platform
import signal
import sys
import threading

from helpers.constants import VERSION
from helpers.logger import setup_logger
from services.MQTTService import MQTTService
from services.SilenceServerService import SilenceServerService

# Expected keys and types of configuration.json (bool keys also accept 0/1).
CONFIGURATION_SCHEMA = {
    "TCPServer": {
        "BasePort": int,
        "bridgeMode": (bool, int),
        "silenceHOST": str,
        "silencePORT": int,
        "SaveToDB": (bool, int),
        "keepAliveInterval": (int, float),
        "BMScellVoltage_pooling_interval": (int, float),
    },
    "Logging": {"LogToFile": (bool, int), "LogLevel": (int, str), "Timezone": str},
    "MQTT": {
        "Enabled": (bool, int),
        "MQTTbroker": str,
        "MQTTport": int,
        "MQTTuser": str,
        "MQTTpass": str,
        "TopicPrefix": str,
    },
}


def load_configuration(path):
    """Read the configuration and stop with a clear message if a key is missing or wrong."""
    with open(path) as configuration_file:
        configuration = json.load(configuration_file)

    # Configurations written before multi-scooter support: one IMEI, serverPORT, no Timezone.
    if "IMEI_List" not in configuration and "IMEI" in configuration:
        configuration["IMEI_List"] = [configuration.pop("IMEI")]
    tcp_server, logging_section = configuration.get("TCPServer"), configuration.get("Logging")
    if isinstance(tcp_server, dict) and "BasePort" not in tcp_server and "serverPORT" in tcp_server:
        tcp_server["BasePort"] = tcp_server.pop("serverPORT")
    if isinstance(logging_section, dict):
        logging_section.setdefault("Timezone", "Europe/Berlin")

    imei_list = configuration.get("IMEI_List")
    if not isinstance(imei_list, list) or not imei_list:
        raise SystemExit(f"{path}: IMEI_List must be a non-empty list of IMEIs")
    if not all(isinstance(imei, str) and imei.isdigit() for imei in imei_list):
        raise SystemExit(f"{path}: every IMEI in IMEI_List must be a string of digits")
    for section, keys in CONFIGURATION_SCHEMA.items():
        values = configuration.get(section)
        if not isinstance(values, dict):
            raise SystemExit(f"{path}: missing section {section}")
        if section == "MQTT" and not values.get("Enabled"):
            continue
        for key, expected in keys.items():
            if key not in values:
                raise SystemExit(f"{path}: missing key {section}.{key}")
            if not isinstance(values[key], expected):
                raise SystemExit(f"{path}: wrong type for {section}.{key}")
    return configuration


def start_services_for_imei(configuration, imei, index, logger):
    """Start Silence Server and MQTT Service for a given IMEI number."""
    logger.info(f"Logger configured for IMEI: {imei}")

    # Use BasePort and create unique ports for each IMEI
    port = configuration["TCPServer"]["BasePort"] + index
    logger.info(f"Using port {port} for IMEI: {imei}")

    # Start Silence Server with individual port
    server_config = configuration["TCPServer"].copy()
    server_config["serverPORT"] = port  # adding serverPORT

    server = SilenceServerService(server_config, imei)
    server.start()

    # Start MQTT Service if enabled
    mqttService = None
    if configuration["MQTT"]["Enabled"]:
        logger.info(f"Starting MQTT for IMEI: {imei}")
        mqttService = MQTTService(configuration["MQTT"], imei)
        mqttService.start()

    return server, mqttService


def main():
    configuration = load_configuration("configuration.json")
    print("Configuration loaded")

    logger = setup_logger(configuration["Logging"])

    imei_list = configuration["IMEI_List"]
    logger.info(f"Starting services for IMEI list: {imei_list}")
    services = [
        start_services_for_imei(configuration, imei, index, logger)
        for index, imei in enumerate(imei_list)
    ]
    logger.info("All Silence Servers and MQTT Services started...")

    # docker stop sends SIGTERM, Ctrl+C sends SIGINT: both stop the services cleanly.
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())

    exit_code = 0
    while not stopping.wait(5):
        if not all(server.is_alive() for server, _ in services):
            # Exit instead of running without a TCP server: the restart policy takes over.
            logger.error("A TCP server stopped unexpectedly, exiting")
            exit_code = 1
            break

    logger.info("Stopping services...")
    for server, mqttService in services:
        server.stop()
        if mqttService:
            mqttService.stop()
    return exit_code


if __name__ == "__main__":
    print(f"Python version: {platform.python_version()}")
    print(f"Silence-Server version: {VERSION}")
    sys.exit(main())

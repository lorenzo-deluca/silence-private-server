import importlib
import json
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
TEMPLATE = ROOT / "configuration.template.json"
main_module = importlib.import_module("silence-server")


def write_configuration(tmp_path, configuration):
    path = tmp_path / "configuration.json"
    path.write_text(json.dumps(configuration))
    return path


def template():
    return json.loads(TEMPLATE.read_text())


def test_template_is_a_valid_configuration():
    assert main_module.load_configuration(TEMPLATE)["TCPServer"]["BasePort"] == 38955


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda c: c["TCPServer"].pop("BasePort"), "missing key TCPServer.BasePort"),
        (lambda c: c["MQTT"].update(MQTTport="1883"), "wrong type for MQTT.MQTTport"),
        (lambda c: c.pop("Logging"), "missing section Logging"),
        (lambda c: c.update(IMEI_List=[]), "non-empty list"),
        (lambda c: c.update(IMEI_List=["my_imei"]), "string of digits"),
    ],
)
def test_invalid_configuration_stops_with_the_key_name(tmp_path, change, message):
    configuration = template()
    change(configuration)
    with pytest.raises(SystemExit, match=message):
        main_module.load_configuration(write_configuration(tmp_path, configuration))


def test_mqtt_settings_are_not_needed_when_mqtt_is_disabled(tmp_path):
    configuration = template()
    configuration["MQTT"] = {"Enabled": False}
    main_module.load_configuration(write_configuration(tmp_path, configuration))


def test_configuration_from_before_multiple_scooters_still_loads(tmp_path):
    configuration = template()
    del configuration["IMEI_List"], configuration["Logging"]["Timezone"]
    configuration["IMEI"] = "860000000000000"
    configuration["TCPServer"]["serverPORT"] = configuration["TCPServer"].pop("BasePort")
    loaded = main_module.load_configuration(write_configuration(tmp_path, configuration))
    assert loaded["IMEI_List"] == ["860000000000000"]
    assert loaded["TCPServer"]["BasePort"] == 38955
    assert loaded["Logging"]["Timezone"] == "Europe/Berlin"


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


def test_server_starts_and_stops_cleanly_on_sigterm(tmp_path):
    port = free_port()
    configuration = template()
    configuration["IMEI_List"] = ["860000000000000"]
    configuration["TCPServer"].update(BasePort=port, bridgeMode=False)
    configuration["MQTT"]["Enabled"] = False
    write_configuration(tmp_path, configuration)
    server = subprocess.Popen([sys.executable, str(ROOT / "silence-server.py")], cwd=tmp_path)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                assert time.monotonic() < deadline, "server did not start listening"
                time.sleep(0.1)
        server.send_signal(signal.SIGTERM)
        assert server.wait(timeout=10) == 0
    finally:
        server.kill()

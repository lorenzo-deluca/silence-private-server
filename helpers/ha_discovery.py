"""Home Assistant MQTT discovery: one retained message describes the whole scooter.

Uses device-based discovery (Home Assistant 2024.11 or later).
"""

import json
import os

from helpers.constants import MQTT_AVAILABILITY, MQTT_COMMAND, MQTT_STATUS, VERSION

# Status key (scooter_status_definition.json): name, unit, device class, state class.
SENSORS = {
    "status": ("Status", None, None, None),
    "batterySOC": ("Battery", "%", "battery", "measurement"),
    "batteryVoltage": ("Battery voltage", "V", "voltage", "measurement"),
    "batteryCurrent": ("Battery current", "A", "current", "measurement"),
    "batteryTempMin": ("Battery temperature min", "°C", "temperature", "measurement"),
    "batteryTempMax": ("Battery temperature max", "°C", "temperature", "measurement"),
    "motorTemp": ("Motor temperature", "°C", "temperature", "measurement"),
    "inverterTemp": ("Inverter temperature", "°C", "temperature", "measurement"),
    "ambientTemp": ("Ambient temperature", "°C", "temperature", "measurement"),
    "speed": ("Speed", "km/h", "speed", "measurement"),
    "range": ("Range", "km", "distance", "measurement"),
    "odo": ("Odometer", "km", "distance", "total_increasing"),
    "chargedEnergy": ("Charged energy", "kWh", "energy", "total_increasing"),
    "RegeneratedEnergy": ("Regenerated energy", "kWh", "energy", "total_increasing"),
    "DischargedEnergy": ("Discharged energy", "kWh", "energy", "total_increasing"),
    "astraBatterySOC": ("Telematics battery", "%", "battery", "measurement"),
    "latitude": ("Latitude", "°", None, None),
    "longitude": ("Longitude", "°", None, None),
    "heading": ("Heading", "°", None, None),
    "VIN": ("VIN", None, None, None),
    "driveMode": ("Drive mode", None, None, None),
    "rangeByMode": ("Range in this mode", "km", "distance", "measurement"),
    "bmsFlags": ("BMS flags", None, None, None),
    "bmsCurrent": ("BMS current", "A", "current", "measurement"),
    "motorRPM": ("Motor speed", "rpm", None, "measurement"),
    "motorPower": ("Motor power", None, None, "measurement"),
    "busVoltage": ("Bus voltage", "V", "voltage", "measurement"),
    **{
        f"batteryNTC{n}": (f"Battery probe {n}", "°C", "temperature", "measurement")
        for n in range(1, 4)
    },
    **{
        f"Cell{n}Voltage": (f"Cell {n} voltage", "mV", "voltage", "measurement")
        for n in range(1, 15)
    },
}
# Published as "1" / "0".
BINARY_SENSORS = {
    "movementAlarm": ("Movement alarm", None),
    "batteryIn": ("Battery inserted", None),
    "driveReady": ("Ready to ride", "power"),
    "sidestandDown": ("Sidestand", "opening"),
    "warningLights": ("Hazard lights", "problem"),
}
# Command code (helpers/commands_definition.json): button name.
BUTTONS = {
    "TURN_ON_SCOOTER": "Turn on",
    "TURN_OFF_SCOOTER": "Turn off",
    "OPEN_SEAT": "Open seat",
    "FLASH": "Flash lights",
    "BEEP_FLASH": "Beep and flash",
    "POLL": "Request position",
    "SYNC": "Request status",
}
with open(os.path.join(os.path.dirname(__file__), "..", "scooter_status_definition.json")) as f:
    STATUS_TOPICS = {key: value["MQTT_topic"] for key, value in json.load(f).items()}


def discovery_message(discovery_prefix: str, base_topic: str, imei: str) -> tuple[str, str]:
    """Topic and payload announcing one scooter; base_topic is <TopicPrefix>/<IMEI>."""
    node = f"silence_{imei}"

    def entity(platform: str, key: str, name: str, **fields) -> dict:
        return {
            "platform": platform,
            "name": name,
            "unique_id": f"{node}_{key}",
            **{k: v for k, v in fields.items() if v is not None},
        }

    components = {
        key: entity(
            "sensor",
            key,
            name,
            state_topic=f"{base_topic}/{MQTT_STATUS}/{STATUS_TOPICS[key]}",
            unit_of_measurement=unit,
            device_class=device_class,
            state_class=state_class,
        )
        for key, (name, unit, device_class, state_class) in SENSORS.items()
    }
    components["lastUpdate"] = entity(
        "sensor",
        "lastUpdate",
        "Last update",
        state_topic=f"{base_topic}/{MQTT_STATUS}/last-update",
        device_class="timestamp",
        value_template="{{ (value | as_datetime | as_local).isoformat() }}",
    )
    for key, (name, device_class) in BINARY_SENSORS.items():
        components[key] = entity(
            "binary_sensor",
            key,
            name,
            state_topic=f"{base_topic}/{MQTT_STATUS}/{STATUS_TOPICS[key]}",
            device_class=device_class,
            payload_on="1",
            payload_off="0",
        )
    for code, name in BUTTONS.items():
        components[code] = entity(
            "button",
            code,
            name,
            command_topic=f"{base_topic}/{MQTT_COMMAND}/{code}",
            payload_press="PRESS",
        )

    payload = {
        "device": {
            "identifiers": [node],
            "name": f"Silence scooter {imei[-4:]}",
            "manufacturer": "Silence",
            "model": "Scooter with Astra telematics",
        },
        "origin": {
            "name": "silence-private-server",
            "sw_version": VERSION,
            "support_url": "https://github.com/lorenzo-deluca/silence-private-server",
        },
        "availability_topic": f"{base_topic}/{MQTT_AVAILABILITY}",
        "components": components,
    }
    return f"{discovery_prefix}/device/{node}/config", json.dumps(payload)

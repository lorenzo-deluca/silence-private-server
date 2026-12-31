# Silence Private Server

[![CI](https://github.com/lorenzo-deluca/silence-private-server/actions/workflows/ci.yml/badge.svg)](https://github.com/lorenzo-deluca/silence-private-server/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/lorenzo-deluca/silence-private-server)](https://github.com/lorenzo-deluca/silence-private-server/releases)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)
[![Sponsor](https://img.shields.io/static/v1?label=Sponsor&message=%E2%9D%A4&logo=GitHub&color=%23fe8e86)](https://github.com/sponsors/lorenzo-deluca)
[![Buy me a coffee](https://img.shields.io/badge/support-buymeacoffee-222222.svg)](https://www.buymeacoffee.com/lorenzodeluca)

A self-hosted replacement for the Silence/Seat cloud, for the Astra telematics module of **Silence S01** and **SEAT MÓ** electric scooters. Your scooter talks to your own server, its data lands on your MQTT broker and in Home Assistant, and you can still turn it on, open the seat or flash the lights.

Tested on Silence S01 Connected, Silence S01+ and SEAT MÓ. No scooter at hand? [Try it with the simulator](#try-it-without-a-scooter).

> [!WARNING]
> This project was built by analysing the traffic between the scooter and the Silence servers. It is not sponsored or supported by **Silence** or **Seat**. If you work there and would like to collaborate, write to [me@lorenzodeluca.dev](mailto:me@lorenzodeluca.dev?subject=[GitHub]Silence-Private-Server).

The project started from an idea by [Andrea Gasparini](https://www.linkedin.com/in/andrea-gasparini-a14824143) ([@88gaspa88](https://github.com/88gaspa88)), with technical contributions from the [elektroroller-forum.de](https://www.elektroroller-forum.de/viewforum.php?f=128) community. If you like it, put a :star: on the repository or support it with GitHub Sponsors.

## Contents

- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configure the Astra module](#configure-the-astra-module)
- [Try it without a scooter](#try-it-without-a-scooter)
- [Configuration](#configuration)
- [MQTT](#mqtt)
- [Home Assistant](#home-assistant)
- [Security](#security)
- [FAQ](#faq)
- [Contributing](#contributing)

## How it works

```mermaid
flowchart LR
    S["Scooter<br/>(Astra module)"] -- "TCP, port 38955" --> P["silence-private-server"]
    P -. "bridge mode (optional)" .-> C["Silence cloud"]
    P -- "status, availability" --> B[("MQTT broker")]
    B -- "commands" --> P
    B <--> H["Home Assistant"]
```

1. You point the Astra module to your public IP or dynamic DNS name instead of the Silence server, and forward the TCP port to the host running this server.
2. The scooter connects periodically and sends binary reports. The server decodes them (see [docs/protocol.md](docs/protocol.md)) and publishes every value on MQTT.
3. Commands published on MQTT are queued and sent to the scooter the next time it is connected.
4. With `bridgeMode` on, everything is also forwarded to the Silence cloud, so the official app keeps working.

Each IMEI gets its own TCP port: `BasePort` for the first scooter in `IMEI_List`, `BasePort + 1` for the second, and so on.

## Quick start

You need a host that runs 24/7, Docker, and an MQTT broker.

1. Find the IMEI of your scooter: in the Silence app open *My Vehicles*, your scooter, *Technical Sheet*. If you cannot find it, start the server anyway: the IMEI shows up in the log at the first connection.

   <img src="images/SilenceApp-IMEI.png" alt="IMEI in the Silence app" height="400" />

2. Copy `configuration.template.json` to `configuration.json` and set at least `IMEI_List`, `bridgeMode` and the `MQTT` section (see [Configuration](#configuration)).
3. Start the server:

   ```shell
   docker run -d --name silence-server --restart unless-stopped \
     -p 38955:38955 \
     -v "$PWD/configuration.json:/app/configuration.json:ro" \
     ghcr.io/lorenzo-deluca/silence-private-server:latest
   ```

   The image is published for amd64, arm64 and arm/v7 (Raspberry Pi). The server runs as an unprivileged user (UID 1000). If you mount `/app/logs` for `LogToFile` or `SaveToDB`, the container gives that folder to this user at start, files left by older images included. With `--user` it does not: make the folder writable by the user you choose.

4. Forward TCP port 38955 of your router to the host, then [configure the Astra module](#configure-the-astra-module).

To build the image yourself use `docker build -t silence-private-server .`. To run without Docker use Python 3.11 or newer: `pip install -r requirements.txt` and `python silence-server.py`.

## Configure the Astra module

You need a serial connection to the module, through the OBD port under the seat.

<img src="images/Silence_UnderSeat.jpg" alt="OBD port under the seat" height="350" />

![OBD pinout](images/SilenceSeatOBD.png)

1. Connect TX, RX and GND to an RS-232 adapter (a null-modem cable and a cheap RS-232 to USB adapter work).

   ![RS-232 pinout](images/pinout.png)

2. Open a serial terminal at **115200 baud, 8N1**.
3. Send `$IPAD1,<your public IP or DNS name>`. To use a port other than 38955, also send `$PORT1,<port>`.

The original values are `api.connectivity.silence.eco` and port `38955`: write them back to return to the Silence cloud.

## Try it without a scooter

The [simulator](docs/simulator.md) plays the Astra module: it logs in to your server, sends the same binary reports, answers the commands, and gives you a web page to ride it. Use it to try the server, to build a Home Assistant dashboard or to test a change.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/simulator-dark.png">
  <img src="images/simulator-light.png" alt="The simulator page: the scooter, its controls and a map of its position on the left, the frames exchanged with the server on the right" width="800">
</picture>

Add the IMEI `860000000000000` to `IMEI_List`, set `bridgeMode` to `false`, start the server and then, from a clone of this repository:

```shell
python -m tools.scooter_simulator --imei 860000000000000 --server 127.0.0.1:38955
```

Open <http://127.0.0.1:8765>. It needs Python 3.11 or newer and nothing else; [docs/simulator.md](docs/simulator.md) has the options and a list of things to check.

## Configuration

`configuration.json` is checked at startup: a missing or mistyped key stops the server with a message that names it.

A configuration from before multi-scooter support still works: `"IMEI": "..."` is read as a one-scooter `IMEI_List`, and `TCPServer.serverPORT` as `BasePort`.

| Key | Default | Description |
|---|---|---|
| `IMEI_List` | | IMEIs of your scooters, as strings |
| `TCPServer.BasePort` | `38955` | TCP port of the first scooter |
| `TCPServer.bridgeMode` | `true` | Also forward everything to the Silence cloud, so the official app keeps working. When the cloud does not answer, the server goes on without it and tries again every minute; the reports of the meantime are not forwarded later |
| `TCPServer.silenceHOST`, `silencePORT` | `api.connectivity.silence.eco`, `38955` | Silence cloud address for bridge mode |
| `TCPServer.SaveToDB` | `false` | Store every frame in `logs/silenceLOG.db` (SQLite) |
| `TCPServer.keepAliveInterval` | `15` | Seconds between keep-alives sent to the scooter, `0` to disable |
| `TCPServer.BMScellVoltage_pooling_interval` | `600` | Seconds between extended CAN reads (cell voltages, RPM, power, drive mode…) while the scooter is on, `0` to disable. 20 gives near real-time data |
| `Logging.LogToFile` | `false` | Also log to `logs/` |
| `Logging.LogLevel` | `20` | Python log level: 10 debug, 20 info, 30 warning |
| `Logging.Timezone` | `Europe/Berlin` | Time zone of the log timestamps |
| `MQTT.Enabled` | `true` | Publish on MQTT; the other MQTT keys are only needed when this is on |
| `MQTT.MQTTbroker`, `MQTTport` | | Broker address and port |
| `MQTT.MQTTuser`, `MQTTpass` | `""` | Broker credentials, empty for none |
| `MQTT.TLS` | `false` | Connect to the broker over TLS |
| `MQTT.CACerts` | system CAs | Optional path to the CA bundle for TLS |
| `MQTT.HomeAssistantDiscovery` | `false` | Announce each scooter to Home Assistant (see below) |
| `MQTT.DiscoveryPrefix` | `homeassistant` | Home Assistant discovery prefix |
| `MQTT.TopicPrefix` | `home/silence-server` | Root of all topics |

## MQTT

All topics start with `<TopicPrefix>/<IMEI>`.

| Topic | Direction | Content |
|---|---|---|
| `…/status/<name>` | published, retained | One value per topic, names in `scooter_status_definition.json` (for example `SOCbatteria`, `odo`, `latitude`, `heading`, `status`) |
| `…/status/last-update` | published, retained | Time of the last report |
| `…/availability` | published, retained | `online` while the server is connected to the broker, `offline` otherwise (last will) |
| `…/command/<CMD>` | subscribed | Send a command, any payload |
| `…/command/<CMD>/result` | published | Result of the command |

Commands are queued and sent when the scooter is connected. Retained messages on the command topics are ignored, so a command never runs twice.

| Command | Effect |
|---|---|
| `TURN_ON_SCOOTER` | Turn on |
| `TURN_OFF_SCOOTER` | Turn off |
| `OPEN_SEAT` | Open the seat |
| `FLASH` | Flash the lights |
| `BEEP_FLASH` | Horn and lights |
| `STOP_FLASH` | Stop flashing |
| `POLL` | Ask for a report now |
| `SYNC` | Ask for a full status snapshot now |
| `RAW_COMMAND` | Send any Astra command; payload `{"command": "$POLL\r\n", "timeout": 10, "maxretry": 1}` |

Example: `mosquitto_pub -t home/silence-server/<IMEI>/command/OPEN_SEAT -m PRESS`.

## Home Assistant

There are three ways to get the scooter in Home Assistant, pick one:

- **MQTT discovery**: set `"HomeAssistantDiscovery": true` and the scooter appears as a device with its sensors and buttons (Home Assistant 2024.11 or newer).
- **The [Silence Scooter integration](https://github.com/noiwid/silence-scooter-homeassistant)** by [@noiwid](https://github.com/noiwid): a complete integration built on this server's topics.
- **The YAML package** in [`packages/scooter_package.yaml`](packages/scooter_package.yaml): replace `YOUR_SCOOTER_IMEI` with your IMEI.

![Home Assistant device](images/HA_DeviceDatas.jpg)

<details>
<summary>Example dashboard (needs <code>vertical-stack-in-card</code>, <code>mini-graph-card</code> and <code>bar-card</code> from HACS)</summary>

![Dashboard 1](images/HA_Lovelace1.png)
![Dashboard 2](images/HA_Lovelace2.png)

```YAML
type: custom:vertical-stack-in-card
cards:
  - type: picture
    image: local/dark_logo.png
  - type: custom:bar-card
    height: 35px
    entities:
      - entity: sensor.silence_batterysoc
        name: Battery SoC
  - type: horizontal-stack
    cards:
      - type: button
        name: 'OFF'
        entity: button.silence_scooter_device_command_off
        tap_action:
          action: toggle
      - type: button
        name: OPEN SEAT
        icon: mdi:seat-passenger
        entity: button.silence_scooter_device_command_open_seat
        tap_action:
          action: toggle
      - type: button
        entity: button.silence_scooter_device_silence_on
        name: 'ON'
        icon: mdi:scooter
        tap_action:
          action: toggle
      - type: button
        entity: button.silence_scooter_device_command_flash
        name: FLASH
        icon: mdi:flash-outline
        tap_action:
          action: toggle
      - type: button
        entity: button.silence_scooter_device_command_beep_flash
        name: BEEP FLASH
        icon: mdi:air-horn
        tap_action:
          action: toggle
  - type: entities
    entities:
      - entity: sensor.silence_status
        name: Status
      - entity: sensor.odo
        name: Odometer
      - entity: sensor.silence_range
        name: Range
      - entity: sensor.silence_velocity
        name: Speed
      - entity: sensor.silence_lastreporttime
        name: Last Update
  - type: glance
    title: Scooter
    entities:
      - entity: sensor.silence_name
        name: Name
      - entity: sensor.silence_color
        name: Color
      - entity: sensor.silence_model
        name: Model
      - entity: sensor.silence_manufacturedate
        name: Manufacture
      - entity: sensor.silence_frameno
        name: Frame
      - entity: sensor.silence_imei
        name: IMEI
      - entity: sensor.silence_alarmactivated
        name: Alarm
      - entity: sensor.silence_batteryout
        name: Battery Out
      - entity: sensor.silence_charging
        name: In Charging
    show_icon: false
  - type: map
    entities:
      - entity: device_tracker.silence_scooter_tracker
    dark_mode: true
    hours_to_show: 48
  - type: horizontal-stack
    title: Temperatures
    cards:
      - type: custom:mini-graph-card
        hours_to_show: 24
        points_per_hour: 10
        entities:
          - entity: sensor.silence_motortemperature
            name: Motor
          - entity: sensor.silence_invertertemperature
            name: Inverter
          - entity: sensor.silence_batterytemperature
            name: Battery
  - type: vertical-stack
    title: Voltages
    cards:
      - type: history-graph
        title: Cells
        entities:
          - entity: sensor.silence_cell1voltage
            name: Cell1
          - entity: sensor.silence_cell2voltage
            name: Cell2
          - entity: sensor.silence_cell3voltage
            name: Cell3
          - entity: sensor.silence_cell4voltage
            name: Cell4
          - entity: sensor.silence_cell5voltage
            name: Cell5
          - entity: sensor.silence_cell6voltage
            name: Cell6
          - entity: sensor.silence_cell7voltage
            name: Cell7
          - entity: sensor.silence_cell8voltage
            name: Cell8
          - entity: sensor.silence_cell9voltage
            name: Cell9
          - entity: sensor.silence_cell10voltage
            name: Cell10
          - entity: sensor.silence_cell11voltage
            name: Cell11
          - entity: sensor.silence_cell12voltage
            name: Cell12
          - entity: sensor.silence_cell13voltage
            name: Cell13
          - entity: sensor.silence_cell14voltage
            name: Cell14
      - type: history-graph
        entities:
          - entity: sensor.silence_voltbatteria
            name: Battery
```
</details>

## Security

- The IMEI is the only thing that identifies the scooter, and the Astra link is not encrypted: anyone who knows the IMEI and reaches the port can pretend to be your scooter. Forward only the ports you use.
- Anyone who can publish on `<TopicPrefix>/<IMEI>/command/#` can turn the scooter on and open the seat. Protect your broker with credentials and ACLs, and use `TLS` if it is not on your local network.
- `configuration.json` and `logs/` hold your IMEI, VIN and GPS positions: never share them in issues.

Report vulnerabilities privately, see [SECURITY.md](SECURITY.md).

## FAQ

**Which cable do I need?** A null-modem RS-232 cable with an RS-232 to USB adapter: connect TX, RX and GND and open a serial terminal.

**The app does not show the IMEI of my SEAT MÓ.** Start the server: the IMEI appears in the log at the first connection. The serial terminal shows it too.

**Can I go back to the Silence cloud?** Yes, set `$IPAD1,api.connectivity.silence.eco` and `$PORT1,38955` again. With `bridgeMode` on you never lose the official app in the first place.

## Contributing

Bug reports, captures of new firmware and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [protocol notes](docs/protocol.md). For questions open an issue or write to [me@lorenzodeluca.dev](mailto:me@lorenzodeluca.dev?subject=[GitHub]silence-private-server).

## License

[GNU AGPLv3](LICENSE) © [Lorenzo De Luca](https://lorenzodeluca.dev)

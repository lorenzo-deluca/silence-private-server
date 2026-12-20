# Scooter simulator

`tools/scooter_simulator.py` plays the Astra module of a scooter, so you can try the server, a Home Assistant setup or a change to the code without a scooter. It logs in to your server with an IMEI, sends the binary reports a real module sends, answers the commands of the server, and serves a web page where you ride it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/simulator-dark.png">
  <img src="../images/simulator-light.png" alt="The simulator page: the scooter, its controls and a map of its position on the left, the frames exchanged with the server on the right" width="800">
</picture>

It is built from the [protocol notes](protocol.md) and from captures of a real module (firmware 7.0.61.35), and `tests/test_scooter_simulator.py` runs it against the real server in CI. It is a test tool, not a second scooter: see its [limits](#limits).

## Run it

You need a clone of this repository and Python 3.11 or newer. The simulator uses the standard library only.

1. In the `configuration.json` of the server, add the IMEI of the simulated scooter and turn bridge mode off:

   ```json
   "IMEI_List": ["860000000000000"],
   "TCPServer": { "BasePort": 38955, "bridgeMode": false }
   ```

   > [!WARNING]
   > With `bridgeMode` on, the server forwards everything to the Silence cloud, the made-up scooter included. Keep it off on a server you test with the simulator.

   Every IMEI has its own port: the first of the list listens on `BasePort`, the second on `BasePort + 1`, and so on.

2. Start the server, then the simulator from the root of the repository:

   ```shell
   python -m tools.scooter_simulator --imei 860000000000000 --server 127.0.0.1:38955
   ```

3. Open <http://127.0.0.1:8765>.

| Option | Default | Meaning |
|---|---|---|
| `--imei` | `860000000000000` | IMEI to log in with; it must be in `IMEI_List` |
| `--server` | `127.0.0.1:38955` | Host and port of the server, the port being the one of that IMEI |
| `--listen` | `127.0.0.1:8765` | Address of the web page |
| `--interval` | `10` | Seconds between periodic reports |

To test a server on another machine change `--server`. The page has no password and whoever opens it drives the simulated scooter: leave `--listen` on `127.0.0.1` unless you trust the network.

## The page

**Scooter** is the state the reports are built from. Change a control and a report leaves at once, with the reason a real module gives (power on, journey start, journey stop). While you ride, the position follows speed and heading, the odometer counts and the battery drains; with the charger plugged it fills up. All at the pace of a real scooter, so use the *Battery* and *Odometer* controls to jump ahead.

To put the scooter somewhere, drag the marker on the map or click where it should be: a report with the new position leaves at once. While you ride, the marker follows. The map loads Leaflet and the OpenStreetMap tiles from the internet; offline, use the *Latitude* and *Longitude* fields.

**Link to the server** shows what travels on the TCP connection, newest first: the Z packets sent (`TX`), the acknowledgements and the commands received with the answer given (`RX`). *Waiting* counts the reports the server has not acknowledged yet.

**Disconnect** cuts the link like a scooter that loses its mobile network. Reports wait (the last 10) and leave together at the next login, flagged as stored, as a real module does.

## Check your setup

With the simulator online, this is what a working server does. The topics are under `<TopicPrefix>/<IMEI>/`.

| Do this | Expect |
|---|---|
| Start the simulator | The page says *Online*. `status/VIN` is `UCYS0000000000000`, `status/status` is `0`, `availability` is `online`. With `HomeAssistantDiscovery` on, Home Assistant shows a new device |
| Tick *Power*, then untick *Sidestand down* | `status/status` goes to `2`, then `3` |
| Move *Speed* and *Heading* | `status/status` is `4`; `status/speed`, `status/heading`, `status/latitude` and `status/longitude` follow |
| Drag the marker on the map | `status/latitude` and `status/longitude` take the new position |
| Set *Speed* back to 0 | A 99-byte *journey stop* packet in the log, `status/status` back to `3` |
| Tick *Charger plugged* | `status/status` is `6` and `status/batteryCurrent` is `10.0` |
| Set *Battery* to 100 | `status/range` is `133` |
| Publish `command/TURN_ON_SCOOTER`, or press the button in Home Assistant | *Power* gets ticked; `command/TURN_ON_SCOOTER/result` reports the answer |
| Publish `command/OPEN_SEAT`, `command/FLASH` or `command/BEEP_FLASH` | *Seat open* for 5 seconds, *Flashing* for 30 |
| Publish `command/POLL`, then `command/SYNC` | A *polled* report, then a `$STMS` line in the log |
| Turn it on and watch the log | `$RCAN` lines as soon as it is on, then every `BMScellVoltage_pooling_interval` seconds; `status/Cell1Voltage` to `status/Cell14Voltage`, `status/driveMode` and `status/motorRPM` get values |
| *Disconnect*, *Send a report now* twice, *Connect* | One packet with *2 stored* reports; the server logs `Bundled Z frame` and takes only the odometer from them |
| Stop the server, then start it again | *Offline, retrying*, then *Online* again with the reports that waited |

To send a command from a shell: `mosquitto_pub -t home/silence-server/860000000000000/command/OPEN_SEAT -m PRESS`.

## Limits

- One firmware, one scooter: packet layouts and answers are those of the captures in `tests/fixtures/`. Other firmware versions may differ.
- It stays inside what the parser reads today. It never sends the unit IDs together with a journey stop (205 bytes), nor a bundle of reports of different sizes: the server does not decode those yet, see [What the parser does](protocol.md#what-the-parser-does).
- The meaning of the `$FIND` arguments is a guess from the two commands the server sends.
- How the battery probes read with `$RCAN,189` encode a temperature below zero is not known, so the battery temperature stops at 0 °C.
- The mobile network is perfect: no latency, no half-received frame.
- In bridge mode it was only tried against a stand-in for the Silence cloud, never against the real one.

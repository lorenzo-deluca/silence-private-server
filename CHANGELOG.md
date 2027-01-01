# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions are dates (`vYYYY.M.D`).

## [Unreleased]

### Added
- MQTT availability topic with a last will, retained status values and TLS to the broker.
- Optional Home Assistant MQTT discovery (`HomeAssistantDiscovery`).
- Heading (direction of travel, degrees from north) on `status/heading` ([#20](https://github.com/lorenzo-deluca/silence-private-server/issues/20)).
- Multi-arch Docker image on `ghcr.io` and a GitHub release for every tag.
- Configuration check at startup, with a message that names the wrong key.
- Protocol notes in `docs/protocol.md`, a security policy and contribution guide.
- Tests on anonymised real captures, an end-to-end test with a real MQTT broker, lint, type check, coverage and dependency audit in CI.
- A scooter simulator with a web page, to try the server without a scooter: `tools/scooter_simulator.py`, with a map to move it around, see [docs/simulator.md](docs/simulator.md).

### Changed
- Commands and status are isolated per scooter when more than one IMEI is configured.
- The Docker image runs as an unprivileged user on Python 3.14 and reports its release version.
- paho-mqtt 2.
- Python 3.11 or newer is required.

### Fixed
- The image stopped with `Permission denied` on a `logs/` volume written by an older image, which ran as root.
- A `configuration.json` from before multi-scooter support (`IMEI`, `TCPServer.serverPORT`, no `Logging.Timezone`) loads again.
- `packages/scooter_package.yaml` did not load because of a wrong indentation.
- Expired commands are dropped instead of being sent late.
- The TCP server limits connections and frame size, stops cleanly on SIGTERM and fails fast when its port is busy.
- `LogLevel` applies to the console, and the configuration is no longer printed at startup.
- A range of 128 km or more was published as a negative number.
- In bridge mode the scooter got the answer to its login 10 seconds late when the cloud answered with a bare acknowledgement.
- In bridge mode a Silence cloud that was down, silent or disconnected also cut the scooter off from this server, so MQTT and Home Assistant got nothing. The server now goes on without the cloud and tries it again every minute.

### Security
- Private vulnerability reporting enabled, see `SECURITY.md`.

## [v2026.9.17] - 2026-09-17

### Fixed
- Socket EOF no longer causes a busy loop, the MQTT connection is retried at startup, backlogged bundles no longer show up as live rides, and `$STMS` decoding fixes ([#19](https://github.com/lorenzo-deluca/silence-private-server/pull/19)).

## [v2026.9.9] - 2026-09-09

### Added
- Several scooters on one server ([#8](https://github.com/lorenzo-deluca/silence-private-server/pull/8)).
- Extended CAN sensors: drive mode, sidestand, range by mode, BMS flags, motor RPM and power ([#15](https://github.com/lorenzo-deluca/silence-private-server/pull/15)).
- `SYNC` command and `$STMS` decoding ([#18](https://github.com/lorenzo-deluca/silence-private-server/pull/18)).

### Fixed
- Bundled Z frames, corrupt frames at shutdown and a crash in the command service.

## [v2024.8.23] - 2024-08-23

First release.

[Unreleased]: https://github.com/lorenzo-deluca/silence-private-server/compare/v2026.9.17...HEAD
[v2026.9.17]: https://github.com/lorenzo-deluca/silence-private-server/compare/v2026.9.9...v2026.9.17
[v2026.9.9]: https://github.com/lorenzo-deluca/silence-private-server/compare/v2024.8.23...v2026.9.9
[v2024.8.23]: https://github.com/lorenzo-deluca/silence-private-server/releases/tag/v2024.8.23

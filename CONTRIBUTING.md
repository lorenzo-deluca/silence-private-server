# Contributing

Thanks for helping! Bug reports, captures from other scooters or firmware versions, and pull requests are all welcome.

## Development setup

Python 3.11 or newer:

```shell
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
```

Before opening a pull request, run what CI runs:

```shell
ruff check . && ruff format --check .
mypy
pytest --cov
```

The end-to-end test needs an MQTT broker and is skipped otherwise:

```shell
docker run -d -p 1883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
MQTT_TEST_BROKER=127.0.0.1:1883 pytest -m e2e
```

CI also builds the Docker image and checks that it starts and stops cleanly.

No scooter is needed to try a change: the [simulator](docs/simulator.md) plays one against your local server.

## Pull requests

- One topic per pull request, with a test for every behaviour change.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `fix(parser): …`, `feat(mqtt): …`, `docs: …`.
- Keep MQTT topics and configuration keys backwards compatible: Home Assistant setups and other integrations depend on them.
- Decoding changes must agree with [docs/protocol.md](docs/protocol.md) and the real captures in `tests/fixtures/`; update the document when you learn something new.

## Sharing a capture

Captures of the module's serial debug output are the best way to improve the decoder, but they contain your VIN, IMEI, unit IDs and GPS positions. **Never attach a raw capture to an issue.** Turn it into an anonymised fixture first:

```shell
python tools/anonymize_capture.py my_capture.txt > tests/fixtures/my_capture.json
```

The tool keeps only the packets whose CRC checks out, replaces the VIN, unit IDs, battery ID and position with placeholders, and stores the module's own readings as the expected values. Read the output before committing it: the report timestamps are kept. `tests/test_real_captures.py` replays every fixture in that folder.

## Releases

Maintainers tag `vYYYY.M.D` on `master`. The release workflow publishes the multi-arch image to `ghcr.io/lorenzo-deluca/silence-private-server` and creates the GitHub release. Update [CHANGELOG.md](CHANGELOG.md) first.

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md).

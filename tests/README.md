# Tests

Unit tests for the silence-private-server, focused on the message parser
(`helpers/messageParser.py`) — the component most prone to subtle breakage
when the scooter firmware or CAN layout changes.

## What is covered

- `test_real_captures.py`: anonymised packets from a real scooter (`fixtures/`), replayed
  against the parser and compared with the values the module itself printed. Known gaps
  are strict `xfail` tests: they fail the build the day they start passing.
- `test_messageParser.py`: hand-crafted frames for each decoding rule (bundles, corrupt
  frames, extended CAN, `$STMS`, scooter off).
- `test_services.py`, `test_commandService.py`, `test_ha_discovery.py`, `test_main.py`,
  `test_logger.py`: TCP server, command queue, MQTT, configuration, logging and shutdown.
- `test_anonymize_capture.py`: the tool that turns serial captures into fixtures.
- `test_scooter_simulator.py`: the simulator of `tools/scooter_simulator.py` holds a whole
  session with the real TCP server (login, commands, CAN reads, a ride, a lost link), also
  in bridge mode with a stand-in for the Silence cloud.
- `test_e2e.py`: a fake scooter replays a capture through the real server and a real MQTT
  broker, then receives a command sent over MQTT.

The whole suite runs in about 15 seconds.

## How to run

From the repo root:

```bash
pip install -r requirements-dev.txt
pytest --cov
```

The end-to-end test runs only when a broker is available:

```bash
docker run -d -p 1883:1883 eclipse-mosquitto:2 mosquitto -c /mosquitto-no-auth.conf
MQTT_TEST_BROKER=127.0.0.1:1883 pytest -m e2e
```

Tests are also run automatically on every push and pull request via
GitHub Actions (see `.github/workflows/ci.yml`), on every supported
Python version, together with `ruff`, `mypy` and a dependency audit.

## How to add a new test

1. Open `tests/test_messageParser.py`.
2. Group with related tests (extended CAN, debundling, etc.).
3. Prefer hand-crafted binary frames over captured ones — they make it
   obvious which bytes encode what. Helpers like `bytearray(94)` and
   direct index assignment (`frame[82] = 4`) keep the test readable.
4. If your test needs to assert on side effects of `pub.sendMessage`,
   use `monkeypatch.setattr(mp.pub, "sendMessage", ...)` — the
   `test_corrupt_odo_skips_publish` test shows the pattern.

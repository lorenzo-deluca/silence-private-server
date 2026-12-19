# Security policy

## Supported versions

Security fixes go into the latest release only.

## Reporting a vulnerability

Please don't open a public issue. Report it privately through
[GitHub security advisories](https://github.com/lorenzo-deluca/silence-private-server/security/advisories/new)
or by email to [me@lorenzodeluca.dev](mailto:me@lorenzodeluca.dev).
Include the version, your deployment (Docker or script) and the steps to
reproduce; leave out your IMEI, VIN and positions.

## What to keep in mind when you run the server

- The scooter reaches the server over the Internet, so the TCP port is open
  to anyone. The server recognises the scooter only by its IMEI: treat the
  IMEI as a secret and keep it out of logs, screenshots and issues.
- The Astra protocol is not encrypted: anyone on the network path between
  the scooter and the server can read its data.
- MQTT commands can switch the scooter on and open the seat. Keep the broker
  on your local network and protect it with a username and password.
- `configuration.json` and the `logs/` folder contain credentials, the IMEI
  and positions: keep them private.

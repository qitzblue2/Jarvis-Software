# Security

## Defaults
- Every service binds to **127.0.0.1**. Nothing is exposed to your network unless you change
  `MQTT_BIND` or `JARVIS_API_HOST` yourself, and nothing should ever be port-forwarded to the internet.
- There are no default passwords. Local secrets are random (`./jarvis secrets init`), stored in
  `.env` with mode 600, and never committed.
- MQTT: anonymous access is disabled, every device has its own login (PBKDF2-SHA512 hashes),
  and per-device topic ACLs mean a device can't read or forge another device's messages.
  Automated tests check this against a real broker.
- Device commands use a fixed allowlist per device type with validated arguments. There are no
  shell, motor, lock or alarm commands. A command counts as successful only after the device
  acknowledges it.
- Logs redact tokens, keys, passwords and `Authorization` headers.
- No LLM output is ever executed (this rule carries into the brain phase).
- Camera and microphone are off by default, with visible indicators. Raw audio isn't stored,
  and snapshots are off by default with people blurred.
- The installer asks before every system change, never touches firewall, boot, disk or network
  configuration, and logs everything it does.

## Known limitations (current phase)
- MQTT on your LAN is password-protected but **not encrypted** (no TLS yet). Keep it on a
  trusted home network or VPN. TLS for MQTT is planned.
- The web API, login and dashboard (Argon2id, sessions, CSRF and rate limiting) are part of the
  next phase.
- `config/mosquitto/passwd` is world-readable inside the project folder so the container can read
  it. It holds only salted hashes. Keep the project folder in your own home directory.

## Reporting
This is a personal project. If you find a problem, open a private issue on your own repository
or fix it locally. Never post keys, `.env` contents or backups publicly.

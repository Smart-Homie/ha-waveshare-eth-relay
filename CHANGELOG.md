# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Modbus RTU over TCP protocol layer with CRC, strict response and echo checks.
- Write-command guard: pulse and door opener channels only accept flash-on and off.
- Persistent asyncio client with backoff and detection of foreign clients.
- Config flow (setup, reconfigure) and options flow for channels, inputs and interlock groups.
- Entities: button, lock, switch, binary_sensor, event and diagnostic sensors.
- Interlock groups and per-channel pulse locks, watchdog with repair issue and
  `waveshare_eth_relay_watchdog` event, start-up safety, control mode enforcement,
  pulses triggered by inputs.
- Control mode writes are rate limited and confirmed by reading back, to protect
  the module's persistent memory.
- Diagnostics download (host redacted).

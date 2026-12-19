"""Constants for the Waveshare ETH Relay integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "waveshare_eth_relay"
MANUFACTURER: Final = "Waveshare"
MODEL: Final = "Modbus POE ETH Relay (C)"
MIN_HA_VERSION: Final = "2026.12.0"

CONF_DEVICE_NAME: Final = "device_name"
DEFAULT_PORT: Final = 4196
DEFAULT_NAME: Final = "Waveshare ETH Relay"

FAST_SCAN_INTERVAL: Final = 0.25
FAST_POLL_EXTRA_S: Final = 1.0
FAST_POLL_MAX_S: Final = 30.0
MODE_CHECK_INTERVAL_S: Final = 30.0
FAILURES_UNTIL_UNAVAILABLE: Final = 3
LOCK_TIMEOUT_S: Final = 10.0
LOCK_MARGIN_S: Final = 0.1
"""Locks stay held one tick longer than the pulse (DECISIONS D-018)."""
WATCHDOG_GRACE_S: Final = 1.0

EVENT_WATCHDOG: Final = f"{DOMAIN}_watchdog"
EVENT_TYPE_PRESSED: Final = "pressed"
EVENT_TYPE_RELEASED: Final = "released"

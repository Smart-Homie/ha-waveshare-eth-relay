"""Diagnostics download (host masked, SPEC section 7)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .runtime import RelayConfigEntry

TO_REDACT = {CONF_HOST, "host", "configuration_url"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RelayConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    data = coordinator.data
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "firmware": runtime.firmware,
        "state": {
            "coils": list(data.coils) if data else None,
            "inputs": list(data.inputs) if data else None,
            "control_modes": list(data.modes) if data and data.modes else None,
        },
        "communication": {
            "connected": runtime.client.connected,
            "healthy": coordinator.healthy,
            "consecutive_failures": coordinator.consecutive_failures,
            "error_count": coordinator.error_count,
            "last_error": coordinator.last_error,
            "last_error_time": (
                coordinator.last_error_time.isoformat() if coordinator.last_error_time else None
            ),
            "unexpected_data_count": runtime.client.unexpected_data_count,
            "update_interval_s": (
                coordinator.update_interval.total_seconds() if coordinator.update_interval else None
            ),
        },
    }

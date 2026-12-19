"""Runtime data stored on the config entry."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry

from .client import RelayClient
from .controller import RelayController
from .coordinator import RelayCoordinator
from .model import EntryConfig
from .safety import SafetyMonitor


@dataclass(slots=True)
class RelayRuntime:
    """Everything an entry needs at runtime."""

    client: RelayClient
    config: EntryConfig
    coordinator: RelayCoordinator
    controller: RelayController
    safety: SafetyMonitor
    firmware: str
    device_name: str


type RelayConfigEntry = ConfigEntry[RelayRuntime]

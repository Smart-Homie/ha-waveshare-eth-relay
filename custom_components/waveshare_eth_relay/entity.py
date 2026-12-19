"""Base entity for the Waveshare ETH Relay integration."""

from __future__ import annotations

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import RelayCoordinator
from .runtime import RelayConfigEntry, RelayRuntime


class RelayEntity(CoordinatorEntity[RelayCoordinator]):
    """Common device info, unique id and availability."""

    _attr_has_entity_name = True

    def __init__(self, entry: RelayConfigEntry, key: str, index: int) -> None:
        """Create the entity; ``index`` is 1-based (0 for device-level entities)."""
        runtime = entry.runtime_data
        super().__init__(runtime.coordinator)
        self._runtime: RelayRuntime = runtime
        self._attr_unique_id = f"{entry.entry_id}_{key}_{index}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=runtime.device_name,
            sw_version=runtime.firmware,
            configuration_url=f"http://{entry.data[CONF_HOST]}",
        )

    @property
    def available(self) -> bool:
        """Unavailable after 3 consecutive failed polls (SPEC 3.3)."""
        return self.coordinator.healthy

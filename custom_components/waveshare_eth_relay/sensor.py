"""Diagnostic sensors: firmware, control modes, communication errors."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RelayEntity
from .protocol import ControlMode
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0

MODE_OPTIONS = ["normal", "linkage", "toggle", "edge"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the diagnostic sensors."""
    config = entry.runtime_data.config
    entities: list[SensorEntity] = [FirmwareSensor(entry), CommunicationErrorSensor(entry)]
    entities += [
        ControlModeSensor(entry, channel.index, channel.name)
        for channel in config.channels
        if channel.active
    ]
    async_add_entities(entities)


class FirmwareSensor(RelayEntity, SensorEntity):
    """Firmware version read during setup."""

    _attr_translation_key = "firmware"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: RelayConfigEntry) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "firmware", 0)
        self._attr_native_value = entry.runtime_data.firmware

    @property
    def available(self) -> bool:
        """The firmware version is known from setup."""
        return True


class ControlModeSensor(RelayEntity, SensorEntity):
    """Control mode of a channel as read from the module."""

    _attr_translation_key = "control_mode"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = MODE_OPTIONS

    def __init__(self, entry: RelayConfigEntry, index: int, name: str) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "control_mode", index + 1)
        self._index = index
        self._attr_translation_placeholders = {"name": name}

    @property
    def native_value(self) -> str | None:
        """Return the mode name."""
        modes = self.coordinator.data.modes
        if modes is None:
            return None
        value = modes[self._index]
        if value not in ControlMode._value2member_map_:
            return None
        return MODE_OPTIONS[value]


class CommunicationErrorSensor(RelayEntity, SensorEntity):
    """Number of communication errors since start."""

    _attr_translation_key = "communication_errors"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, entry: RelayConfigEntry) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "communication_errors", 0)

    @property
    def available(self) -> bool:
        """Always available so that errors stay visible."""
        return True

    @property
    def native_value(self) -> int:
        """Return the error count."""
        return self.coordinator.error_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the last error and its time."""
        when: datetime | None = self.coordinator.last_error_time
        return {
            "last_error": self.coordinator.last_error,
            "last_error_time": when.isoformat() if when else None,
        }

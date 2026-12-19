"""Binary sensors: relay states, inputs and connectivity."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RelayEntity
from .model import InputConfig, InputType
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0

DEVICE_CLASSES: dict[InputType, BinarySensorDeviceClass | None] = {
    InputType.NONE: None,
    InputType.DOOR: BinarySensorDeviceClass.DOOR,
    InputType.WINDOW: BinarySensorDeviceClass.WINDOW,
    InputType.OPENING: BinarySensorDeviceClass.OPENING,
    InputType.MOTION: BinarySensorDeviceClass.MOTION,
    InputType.BUTTON: None,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    config = entry.runtime_data.config
    entities: list[BinarySensorEntity] = [ConnectivitySensor(entry)]
    entities += [
        RelayStateSensor(entry, channel.index, channel.name)
        for channel in config.channels
        if channel.active
    ]
    entities += [InputSensor(entry, item) for item in config.inputs if item.enabled]
    async_add_entities(entities)


class RelayStateSensor(RelayEntity, BinarySensorEntity):
    """Relay energised yes/no (coil state)."""

    _attr_translation_key = "relay_state"

    def __init__(self, entry: RelayConfigEntry, index: int, name: str) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "relay_state", index + 1)
        self._index = index
        self._attr_translation_placeholders = {"name": name}

    @property
    def is_on(self) -> bool:
        """Return the coil state."""
        return self.coordinator.data.coils[self._index]


class InputSensor(RelayEntity, BinarySensorEntity):
    """Digital input with optional inversion."""

    _attr_translation_key = "input"

    def __init__(self, entry: RelayConfigEntry, config: InputConfig) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "input", config.number)
        self._config = config
        self._attr_name = config.name
        self._attr_device_class = DEVICE_CLASSES[config.device_type]

    @property
    def is_on(self) -> bool:
        """Return the input state after inversion."""
        return self.coordinator.data.inputs[self._config.index] != self._config.inverted


class ConnectivitySensor(RelayEntity, BinarySensorEntity):
    """Connection to the module (diagnostic, always available)."""

    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: RelayConfigEntry) -> None:
        """Initialise the sensor."""
        super().__init__(entry, "connectivity", 0)

    @property
    def available(self) -> bool:
        """Always available so that a lost connection is visible."""
        return True

    @property
    def is_on(self) -> bool:
        """Return True if the last poll succeeded."""
        return self.coordinator.connected

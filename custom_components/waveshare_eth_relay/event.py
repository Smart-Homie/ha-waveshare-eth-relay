"""Event entities for digital inputs."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import EVENT_TYPE_PRESSED, EVENT_TYPE_RELEASED
from .entity import RelayEntity
from .model import InputConfig, InputType
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one event entity per enabled input."""
    async_add_entities(
        InputEvent(entry, item) for item in entry.runtime_data.config.inputs if item.enabled
    )


class InputEvent(RelayEntity, EventEntity):
    """Fires pressed (active) / released (inactive) after inversion."""

    _attr_translation_key = "input_event"
    _attr_event_types = [EVENT_TYPE_PRESSED, EVENT_TYPE_RELEASED]  # noqa: RUF012

    def __init__(self, entry: RelayConfigEntry, config: InputConfig) -> None:
        """Initialise the event entity."""
        super().__init__(entry, "input_event", config.number)
        self._config = config
        self._attr_name = config.name
        if config.device_type is InputType.BUTTON:
            self._attr_device_class = EventDeviceClass.BUTTON
        self._last: bool | None = self._current()

    def _current(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        return data.inputs[self._config.index] != self._config.inverted

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire an event on every change (not for the initial state)."""
        current = self._current()
        if current is not None and self._last is not None and current != self._last:
            self._trigger_event(EVENT_TYPE_PRESSED if current else EVENT_TYPE_RELEASED)
        if current is not None:
            self._last = current
        super()._handle_coordinator_update()

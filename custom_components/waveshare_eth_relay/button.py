"""Pulse buttons for pulse and door opener channels."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RelayEntity
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one button per pulse/door opener channel."""
    async_add_entities(
        PulseButton(entry, channel.index, channel.name)
        for channel in entry.runtime_data.config.channels
        if channel.is_pulse
    )


class PulseButton(RelayEntity, ButtonEntity):
    """Press to send one time-limited pulse."""

    _attr_translation_key = "pulse"

    def __init__(self, entry: RelayConfigEntry, index: int, name: str) -> None:
        """Initialise the button."""
        super().__init__(entry, "button", index + 1)
        self._index = index
        self._attr_name = name

    async def async_press(self) -> None:
        """Send the pulse."""
        await self._runtime.controller.async_pulse(self._index)

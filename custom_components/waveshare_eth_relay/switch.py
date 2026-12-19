"""Switch entities for switch channels."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RelayEntity
from .guard import ChannelUsage
from .protocol import ControlMode
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create switches; none for channels in linkage mode (F1)."""
    async_add_entities(
        RelaySwitch(entry, channel.index, channel.name)
        for channel in entry.runtime_data.config.channels
        if channel.usage is ChannelUsage.SWITCH and channel.coupling is not ControlMode.LINKAGE
    )


class RelaySwitch(RelayEntity, SwitchEntity):
    """On/off relay without time limit."""

    _attr_translation_key = "relay"

    def __init__(self, entry: RelayConfigEntry, index: int, name: str) -> None:
        """Initialise the switch."""
        super().__init__(entry, "switch", index + 1)
        self._index = index
        self._attr_name = name

    @property
    def is_on(self) -> bool:
        """Return the coil state."""
        return self.coordinator.data.coils[self._index]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the relay on."""
        await self._runtime.controller.async_set_switch(self._index, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the relay off."""
        await self._runtime.controller.async_set_switch(self._index, False)

"""Lock entity for door opener channels (open = pulse)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import RelayEntity
from .guard import ChannelUsage
from .runtime import RelayConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RelayConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one lock per door opener channel."""
    async_add_entities(
        DoorOpenerLock(entry, channel.index, channel.name)
        for channel in entry.runtime_data.config.channels
        if channel.usage is ChannelUsage.DOOR_OPENER
    )


class DoorOpenerLock(RelayEntity, LockEntity):
    """Always locked; open sends a pulse; lock/unlock are not supported."""

    _attr_translation_key = "door_opener"
    _attr_supported_features = LockEntityFeature.OPEN
    _attr_code_format = None

    def __init__(self, entry: RelayConfigEntry, index: int, name: str) -> None:
        """Initialise the lock."""
        super().__init__(entry, "lock", index + 1)
        self._index = index
        self._attr_name = name

    async def async_added_to_hass(self) -> None:
        """Follow the pulse state of the channel."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._runtime.controller.async_add_pulse_listener(
                self._index, self.async_write_ha_state
            )
        )

    @property
    def is_open(self) -> bool:
        """Open while the pulse runs."""
        return self._runtime.controller.pulse_active(self._index)

    @property
    def is_locked(self) -> bool:
        """Locked whenever no pulse runs."""
        return not self.is_open

    async def async_open(self, **kwargs: Any) -> None:
        """Send the pulse."""
        await self._runtime.controller.async_pulse(self._index)

    async def async_lock(self, **kwargs: Any) -> None:
        """Not supported: the door opener is always locked."""
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="lock_not_supported")

    async def async_unlock(self, **kwargs: Any) -> None:
        """Not supported: there is no permanent unlock."""
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="lock_not_supported")

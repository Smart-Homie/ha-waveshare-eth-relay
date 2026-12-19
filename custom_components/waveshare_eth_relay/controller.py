"""Command layer between entities and the client (SPEC section 6).

Entities never talk to the client directly. The controller turns user
actions into guarded client calls and maps every failure to a visible
:class:`HomeAssistantError` (SPEC 1.3).
"""

from __future__ import annotations

from collections.abc import Callable
import logging

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

from .client import RelayClient, RelayCommunicationError
from .const import DOMAIN, LOCK_MARGIN_S, LOCK_TIMEOUT_S
from .coordinator import RelayCoordinator
from .guard import ChannelUsage, SafetyViolation
from .interlock import Interlock, InterlockTimeout
from .model import ChannelConfig, EntryConfig
from .watchdog import PulseWatchdog

_LOGGER = logging.getLogger(__name__)


class RelayController:
    """Executes pulses and switch commands for one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: RelayClient,
        coordinator: RelayCoordinator,
        config: EntryConfig,
        *,
        interlock: Interlock,
        watchdog: PulseWatchdog,
    ) -> None:
        """Initialise the controller."""
        self._hass = hass
        self._client = client
        self._coordinator = coordinator
        self._config = config
        self._interlock = interlock
        self._watchdog = watchdog
        self._pulse_pending: set[int] = set()
        self._switch_pending: set[int] = set()
        self._pulse_active: set[int] = set()
        self._pulse_timers: dict[int, CALLBACK_TYPE] = {}
        self._listeners: dict[int, list[Callable[[], None]]] = {}

    @property
    def config(self) -> EntryConfig:
        """Return the entry configuration."""
        return self._config

    # ------------------------------------------------------------ listeners

    def pulse_active(self, channel: int) -> bool:
        """Return True while a pulse of the integration runs on ``channel``."""
        return channel in self._pulse_active

    def pulse_busy(self, channel: int) -> bool:
        """Return True if a pulse runs or is waiting for its locks (F4)."""
        return channel in self._pulse_pending or self._interlock.pulse_busy(channel)

    def switch_pending(self, channel: int) -> bool:
        """Return True while a switch command for ``channel`` is in progress."""
        return channel in self._switch_pending

    @callback
    def async_add_pulse_listener(self, channel: int, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when the pulse state of ``channel`` changes."""
        self._listeners.setdefault(channel, []).append(listener)

        @callback
        def _remove() -> None:
            self._listeners[channel].remove(listener)

        return _remove

    @callback
    def _notify(self, channel: int) -> None:
        for listener in list(self._listeners.get(channel, [])):
            listener()

    @callback
    def _set_pulse_active(self, channel: int, duration: float) -> None:
        if (cancel := self._pulse_timers.pop(channel, None)) is not None:
            cancel()
        self._pulse_active.add(channel)
        self._notify(channel)

        @callback
        def _end(_now: object) -> None:
            self._pulse_timers.pop(channel, None)
            self._pulse_active.discard(channel)
            self._notify(channel)

        self._pulse_timers[channel] = async_call_later(self._hass, duration, _end)

    # ------------------------------------------------------------- commands

    def _channel(self, index: int, *usages: ChannelUsage) -> ChannelConfig:
        channel = self._config.channels[index]
        if channel.usage not in usages:
            # Entities are only created for matching usages; this is a bug.
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_not_allowed",
                translation_placeholders={"channel": str(channel.number)},
            )
        return channel

    def _raise(self, key: str, channel: ChannelConfig, err: Exception) -> None:
        self._coordinator.record_error(err, notify=True)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={
                "channel": str(channel.number),
                "name": channel.name,
                "error": str(err),
            },
        ) from err

    async def async_pulse(self, index: int, *, from_input: bool = False) -> bool:
        """Send a flash-on pulse (SPEC 6.1).

        Returns False if a pulse triggered by an input was dropped because a
        pulse on the channel is running or waiting (F4). Button and lock
        calls wait for the locks (max 10 s).
        """
        channel = self._channel(index, ChannelUsage.PULSE, ChannelUsage.DOOR_OPENER)
        if from_input and self.pulse_busy(index):
            return False
        self._pulse_pending.add(index)
        try:
            try:
                reservation = await self._interlock.reserve_pulse(index, LOCK_TIMEOUT_S)
            except InterlockTimeout as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="lock_busy",
                    translation_placeholders={"channel": str(channel.number), "name": channel.name},
                ) from err
            self._watchdog.pulse_sent(index)
            try:
                await self._client.pulse(index, channel.ticks)
            except SafetyViolation as err:
                reservation.abort()
                self._watchdog.pulse_failed(index)
                self._raise("safety_violation", channel, err)
            except RelayCommunicationError as err:
                reservation.abort()
                self._watchdog.pulse_failed(index)
                self._raise("pulse_failed", channel, err)
            group_pause = self._config.group_pause(channel.group) if channel.group else 0.0
            # Started after the echo, i.e. after the module started its timer.
            reservation.commit(channel.pulse_seconds + LOCK_MARGIN_S, group_pause)
        finally:
            self._pulse_pending.discard(index)
        _LOGGER.debug("Pulse %.1f s on channel %s", channel.pulse_seconds, channel.number)
        self._set_pulse_active(index, channel.pulse_seconds)
        await self._coordinator.async_request_fast_poll(channel.pulse_seconds)
        return True

    async def async_set_switch(self, index: int, on: bool) -> None:
        """Switch a switch channel; in a group, switching on waits (max 10 s)."""
        channel = self._channel(index, ChannelUsage.SWITCH)
        self._switch_pending.add(index)
        try:
            reserved = False
            if on:
                try:
                    reserved = await self._interlock.reserve_switch_on(index, LOCK_TIMEOUT_S)
                except InterlockTimeout as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="lock_busy",
                        translation_placeholders={
                            "channel": str(channel.number),
                            "name": channel.name,
                        },
                    ) from err
            try:
                await self._client.set_switch(index, on)
            except (SafetyViolation, RelayCommunicationError) as err:
                if reserved:
                    self._interlock.release_switch(index)
                key = "safety_violation" if isinstance(err, SafetyViolation) else "switch_failed"
                self._raise(key, channel, err)
            if not on:
                # Release the group only after the relay is confirmed off.
                self._interlock.release_switch(index)
        finally:
            self._switch_pending.discard(index)
        await self._coordinator.async_request_refresh()

    @callback
    def async_shutdown(self) -> None:
        """Cancel timers and waiting callers."""
        self._interlock.shutdown()
        for cancel in self._pulse_timers.values():
            cancel()
        self._pulse_timers.clear()
        self._pulse_active.clear()

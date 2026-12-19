"""Polling coordinator (SPEC section 3.3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import RelayClient, RelayCommunicationError
from .const import (
    DOMAIN,
    FAILURES_UNTIL_UNAVAILABLE,
    FAST_POLL_EXTRA_S,
    FAST_POLL_MAX_S,
    FAST_SCAN_INTERVAL,
    MODE_CHECK_INTERVAL_S,
)
from .model import EntryConfig

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RelayState:
    """One consistent snapshot of the module."""

    coils: tuple[bool, ...]
    inputs: tuple[bool, ...]
    modes: tuple[int, ...] | None
    modes_fresh: bool = False
    """True if ``modes`` were read in this poll cycle."""


type PollHook = Callable[[RelayState, RelayState | None], Awaitable[None]]


class RelayCoordinator(DataUpdateCoordinator[RelayState]):
    """Poll coils and inputs; control modes every 30 s."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: RelayClient,
        config: EntryConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {client.host}",
            update_interval=timedelta(seconds=config.scan_interval),
            always_update=True,
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=FAST_SCAN_INTERVAL, immediate=True
            ),
        )
        self.client = client
        self._normal_interval = timedelta(seconds=config.scan_interval)
        self._clock = clock
        self._fast_until = 0.0
        self._last_mode_read: float | None = None
        self._modes: tuple[int, ...] | None = None
        self._consecutive_failures = 0
        self._hooks: list[PollHook] = []
        self.error_count = 0
        self.last_error: str | None = None
        self.last_error_time: datetime | None = None

    # ---------------------------------------------------------------- state

    @property
    def healthy(self) -> bool:
        """Return False after 3 consecutive failed polls (SPEC 3.3)."""
        return (
            self.data is not None
            and self.last_update_success
            and self._consecutive_failures < FAILURES_UNTIL_UNAVAILABLE
        )

    @property
    def connected(self) -> bool:
        """Return True if the last poll succeeded."""
        return self.data is not None and self._consecutive_failures == 0

    @property
    def consecutive_failures(self) -> int:
        """Return the number of consecutive failed polls."""
        return self._consecutive_failures

    def add_poll_hook(self, hook: PollHook) -> None:
        """Register a coroutine called after every successful poll."""
        self._hooks.append(hook)

    def record_error(self, err: Exception | str, *, notify: bool = False) -> None:
        """Count a communication error (polls and commands)."""
        self.error_count += 1
        self.last_error = str(err)
        self.last_error_time = dt_util.utcnow()
        if notify:
            self.async_update_listeners()

    def invalidate_modes(self) -> None:
        """Force the control modes to be read in the next poll."""
        self._last_mode_read = None

    # ------------------------------------------------------------ fast poll

    async def async_request_fast_poll(self, pulse_seconds: float) -> None:
        """Poll every 0.25 s until the pulse ends + 1 s, at most 30 s (F12)."""
        now = self._clock()
        until = now + min(pulse_seconds + FAST_POLL_EXTRA_S, FAST_POLL_MAX_S)
        self._fast_until = max(self._fast_until, until)
        self.update_interval = timedelta(seconds=FAST_SCAN_INTERVAL)
        await self.async_request_refresh()

    def _apply_interval(self) -> None:
        if self._clock() < self._fast_until:
            self.update_interval = timedelta(seconds=FAST_SCAN_INTERVAL)
        else:
            self.update_interval = self._normal_interval

    # ---------------------------------------------------------------- poll

    async def _async_update_data(self) -> RelayState:
        previous = self.data
        try:
            coils = tuple(await self.client.read_coils())
            inputs = tuple(await self.client.read_inputs())
            now = self._clock()
            modes_fresh = (
                self._last_mode_read is None or now - self._last_mode_read >= MODE_CHECK_INTERVAL_S
            )
            if modes_fresh:
                self._modes = tuple(await self.client.read_control_modes())
                self._last_mode_read = now
        except RelayCommunicationError as err:
            self._consecutive_failures += 1
            self.record_error(err)
            self._apply_interval()
            if previous is None or self._consecutive_failures >= FAILURES_UNTIL_UNAVAILABLE:
                raise UpdateFailed(str(err)) from err
            _LOGGER.debug("Poll failed (%s/3): %s", self._consecutive_failures, err)
            return previous

        self._consecutive_failures = 0
        state = RelayState(coils, inputs, self._modes, modes_fresh)
        for hook in self._hooks:
            try:
                await hook(state, previous)
            except Exception:
                # Hooks handle their own errors; never let one stop polling.
                _LOGGER.exception("Error in poll hook %s", hook)
        self._apply_interval()
        return state

"""Start-up safety, watchdog reaction, mode enforcement and input triggers.

SPEC sections 6.3 (watchdog), 6.4 (start-up safety, 30 s checks), 6.5
(trigger by inputs) and the clarifications F4-F7.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
import logging
from typing import Final

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from .client import RelayClient, RelayCommunicationError
from .const import EVENT_WATCHDOG
from .controller import RelayController
from .coordinator import RelayCoordinator, RelayState
from .guard import ChannelUsage
from .interlock import Interlock
from .issues import (
    create_issue,
    delete_issue,
    disabled_channel_issue_id,
    group_conflict_issue_id,
    mode_drift_issue_id,
    watchdog_issue_id,
)
from .mode_writes import ModeWriteBudget
from .model import ChannelConfig, Edge, EntryConfig
from .protocol import ControlMode
from .watchdog import PulseWatchdog

_LOGGER = logging.getLogger(__name__)

MODE_WRITE_ATTEMPTS: Final = 2
MODE_READBACK_DELAY: Final = 1.2
"""Wait after a lost answer; longer than the first client backoff step."""
MODE_NAMES: Final = {0: "normal", 1: "linkage", 2: "toggle", 3: "edge"}


class StartupSafetyError(Exception):
    """The module could not be brought into a safe state."""


class SafetyMonitor:
    """Keeps the module in the configured, safe state."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        *,
        client: RelayClient,
        coordinator: RelayCoordinator,
        controller: RelayController,
        config: EntryConfig,
        watchdog: PulseWatchdog,
        interlock: Interlock,
        mode_budget: ModeWriteBudget,
    ) -> None:
        """Initialise the monitor."""
        self._hass = hass
        self._entry_id = entry_id
        self._client = client
        self._coordinator = coordinator
        self._controller = controller
        self._config = config
        self._watchdog = watchdog
        self._interlock = interlock
        self._mode_budget = mode_budget
        self._trigger_tasks: set[asyncio.Task[None]] = set()

    @property
    def _pulse_channels(self) -> list[ChannelConfig]:
        return [c for c in self._config.channels if c.is_pulse]

    # ------------------------------------------------------------- start-up

    async def async_startup(self) -> None:
        """SPEC 6.4: run before any entity becomes available.

        Raises :class:`StartupSafetyError` if the safe state cannot be
        reached; the entry then retries later and stays unavailable.
        """
        try:
            await self._startup()
        except RelayCommunicationError as err:
            raise StartupSafetyError(str(err)) from err

    async def _startup(self) -> None:
        coils = await self._client.read_coils()

        # 1. Pulse / door opener channels that are on -> off.
        for channel in self._pulse_channels:
            if coils[channel.index]:
                _LOGGER.warning(
                    "Channel %s (%s) was on at start-up; switching it off",
                    channel.number,
                    channel.name,
                )
                await self._client.force_off(channel.index)

        # F6: several switches of one group on -> all off; a single one
        # holds its group.
        conflicts = self._group_conflicts(coils)
        for group, indices in conflicts.items():
            _LOGGER.warning(
                "Interlock group %s: channels %s were on together; switching all off",
                group,
                [i + 1 for i in indices],
            )
            for index in indices:
                await self._client.force_off(index)
            self._group_conflict_issue(group, indices)
        for channel in self._switches_in_groups():
            if coils[channel.index] and channel.group not in conflicts:
                self._interlock.claim_switch(channel.index)

        # 2. Control modes: pulse -> normal, switch -> configured; verified.
        modes = await self._client.read_control_modes()
        for channel in self._config.channels:
            target = channel.target_mode
            if target is not None and modes[channel.index] != target:
                _LOGGER.warning(
                    "Channel %s (%s) had control mode %s; setting %s",
                    channel.number,
                    channel.name,
                    MODE_NAMES.get(modes[channel.index], modes[channel.index]),
                    MODE_NAMES[target],
                )
                await self._set_mode_verified(channel, target, MODE_WRITE_ATTEMPTS)

        # In linkage mode the module ignores "off"; check again now that
        # every pulse channel is in normal mode (DECISIONS D-019).
        coils = await self._client.read_coils()
        for channel in self._pulse_channels:
            if coils[channel.index]:
                await self._client.force_off(channel.index)
        coils = await self._client.read_coils()
        still_on = [c.number for c in self._pulse_channels if coils[c.index]]
        if still_on:
            raise StartupSafetyError(f"pulse channels {still_on} cannot be switched off")

        # F5: disabled channels are not touched, only reported.
        self._check_disabled(coils, await self._client.read_control_modes())

    def _switches_in_groups(self) -> list[ChannelConfig]:
        return [
            c
            for c in self._config.channels
            if c.usage is ChannelUsage.SWITCH and c.group is not None
        ]

    def _group_conflicts(self, coils: list[bool]) -> dict[int, list[int]]:
        """Return group -> switch channel indices that are on, if more than one."""
        on_by_group: dict[int, list[int]] = defaultdict(list)
        for channel in self._switches_in_groups():
            if coils[channel.index] and channel.group is not None:
                on_by_group[channel.group].append(channel.index)
        return {g: chans for g, chans in on_by_group.items() if len(chans) > 1}

    def _group_conflict_issue(self, group: int, indices: list[int]) -> None:
        create_issue(
            self._hass,
            group_conflict_issue_id(self._entry_id, group),
            "group_conflict",
            {"group": str(group), "channels": ", ".join(str(i + 1) for i in sorted(indices))},
            severity=ir.IssueSeverity.WARNING,
            fixable=True,
        )

    async def _set_mode_verified(
        self, channel: ChannelConfig, target: ControlMode, attempts: int
    ) -> None:
        """Write a control mode sparingly and confirm it by reading back.

        The module stores the mode persistently and sometimes executes the
        write without answering. So a lost answer is followed by a read, and
        the mode is only written again if it is really wrong.
        """
        budget, index = self._mode_budget, channel.index
        for _ in range(attempts):
            if (reason := budget.refusal(index)) is not None:
                raise StartupSafetyError(f"channel {channel.number}: {reason}")
            await asyncio.sleep(budget.gap())
            budget.written(index)
            try:
                await self._client.set_control_mode(index, target)
            except RelayCommunicationError as err:
                _LOGGER.debug("No confirmation for mode of channel %s: %s", channel.number, err)
                await asyncio.sleep(MODE_READBACK_DELAY)
            try:
                modes = await self._read_back_modes()
            except RelayCommunicationError:
                budget.failed(index)
                raise
            if modes[index] == target:
                return
        budget.failed(index)
        raise StartupSafetyError(
            f"control mode of channel {channel.number} could not be set to {MODE_NAMES[target]}"
        )

    async def _read_back_modes(self) -> list[int]:
        """Read the modes; a request right after a write may get lost once."""
        try:
            return await self._client.read_control_modes()
        except RelayCommunicationError:
            await asyncio.sleep(MODE_READBACK_DELAY)
            return await self._client.read_control_modes()

    def _check_disabled(
        self, coils: list[bool] | tuple[bool, ...], modes: list[int] | tuple[int, ...]
    ) -> None:
        for channel in self._config.channels:
            if channel.active:
                continue
            issue_id = disabled_channel_issue_id(self._entry_id, channel.number)
            on, mode = coils[channel.index], modes[channel.index]
            if on or mode != ControlMode.NORMAL:
                _LOGGER.warning(
                    "Disabled channel %s is not idle (on=%s, mode=%s)", channel.number, on, mode
                )
                create_issue(
                    self._hass,
                    issue_id,
                    "disabled_channel",
                    {
                        "channel": str(channel.number),
                        "on": str(on),
                        "mode": MODE_NAMES.get(mode, str(mode)),
                    },
                    severity=ir.IssueSeverity.WARNING,
                    fixable=False,
                )
            else:
                delete_issue(self._hass, issue_id)

    # ----------------------------------------------------------------- poll

    async def async_on_poll(self, state: RelayState, previous: RelayState | None) -> None:
        """Run all checks for one successful poll (watchdog first)."""
        await self._run_watchdog(state)
        await self._track_switch_groups(state)
        if state.modes_fresh and state.modes is not None:
            await self._enforce_modes(state.modes)
            self._check_disabled(state.coils, state.modes)
        if previous is not None:
            self._handle_triggers(state, previous)

    async def _run_watchdog(self, state: RelayState) -> None:
        for violation in self._watchdog.evaluate(state.coils):
            channel = self._config.channels[violation.channel]
            _LOGGER.error(
                "Watchdog: channel %s (%s) on for %.1f s (%s); switching off",
                channel.number,
                channel.name,
                violation.on_duration,
                violation.reason,
            )
            try:
                await self._client.force_off(channel.index)
            except RelayCommunicationError as err:
                self._coordinator.record_error(err)
                _LOGGER.error(  # noqa: TRY400 - no traceback needed
                    "Watchdog could not switch off channel %s: %s", channel.number, err
                )
            else:
                self._watchdog.switched_off(channel.index)
            on_duration = round(violation.on_duration, 1)
            create_issue(
                self._hass,
                watchdog_issue_id(self._entry_id, channel.number),
                "watchdog",
                {
                    "channel": str(channel.number),
                    "name": channel.name,
                    "on_duration": f"{on_duration:.1f}",
                },
                severity=ir.IssueSeverity.ERROR,
                fixable=True,
            )
            self._hass.bus.async_fire(
                EVENT_WATCHDOG,
                {
                    "entry_id": self._entry_id,
                    "channel": channel.number,
                    "name": channel.name,
                    "on_duration": on_duration,
                },
            )

    async def _track_switch_groups(self, state: RelayState) -> None:
        """Keep group locks in line with switches; stop foreign conflicts."""
        for channel in self._switches_in_groups():
            index = channel.index
            if self._controller.switch_pending(index):
                continue
            if state.coils[index]:
                if not self._interlock.claim_switch(index):
                    assert channel.group is not None
                    _LOGGER.error(
                        "Channel %s (%s) is on while interlock group %s is busy; switching off",
                        channel.number,
                        channel.name,
                        channel.group,
                    )
                    try:
                        await self._client.force_off(index)
                    except RelayCommunicationError as err:
                        self._coordinator.record_error(err)
                    others = [
                        c.index
                        for c in self._config.group_members(channel.group)
                        if state.coils[c.index]
                    ]
                    self._group_conflict_issue(channel.group, sorted({index, *others}))
            elif self._interlock.switch_holds_group(index):
                self._interlock.release_switch(index)

    async def _enforce_modes(self, modes: tuple[int, ...]) -> None:
        failed = False
        for channel in self._config.channels:
            target = channel.target_mode
            if target is None or modes[channel.index] == target:
                continue
            found = modes[channel.index]
            _LOGGER.warning(
                "Control mode of channel %s (%s) is %s instead of %s",
                channel.number,
                channel.name,
                MODE_NAMES.get(found, found),
                MODE_NAMES[target],
            )
            # One attempt only: the watchdog must not wait. The next 30 s check
            # tries again after the cool-down (DECISIONS D-024).
            if not failed:
                try:
                    await self._set_mode_verified(channel, target, 1)
                except (RelayCommunicationError, StartupSafetyError) as err:
                    failed = True
                    _LOGGER.warning(
                        "Control mode of channel %s not corrected: %s", channel.number, err
                    )
                    self._coordinator.record_error(err)
            create_issue(
                self._hass,
                mode_drift_issue_id(self._entry_id, channel.number),
                "mode_drift",
                {
                    "channel": str(channel.number),
                    "name": channel.name,
                    "found": MODE_NAMES.get(found, str(found)),
                    "expected": MODE_NAMES[target],
                },
                severity=ir.IssueSeverity.ERROR if channel.is_pulse else ir.IssueSeverity.WARNING,
                fixable=True,
            )

    # ------------------------------------------------------------- triggers

    def _handle_triggers(self, state: RelayState, previous: RelayState) -> None:
        for channel in self._pulse_channels:
            if channel.trigger_input is None:
                continue
            item = self._config.inputs[channel.trigger_input - 1]
            before = previous.inputs[item.index] != item.inverted
            now = state.inputs[item.index] != item.inverted
            rising, falling = now and not before, before and not now
            if not (rising if channel.trigger_edge is Edge.RISING else falling):
                continue
            if self._controller.pulse_busy(channel.index):
                _LOGGER.debug("Edge on input %s ignored: pulse running (F4)", item.number)
                continue
            task = self._hass.async_create_background_task(
                self._triggered_pulse(channel), f"waveshare_eth_relay trigger {channel.number}"
            )
            self._trigger_tasks.add(task)
            task.add_done_callback(self._trigger_tasks.discard)

    async def _triggered_pulse(self, channel: ChannelConfig) -> None:
        try:
            await self._controller.async_pulse(channel.index, from_input=True)
        except HomeAssistantError as err:
            _LOGGER.error(  # noqa: TRY400 - no traceback needed
                "Pulse on channel %s (%s) triggered by input failed: %s",
                channel.number,
                channel.name,
                err,
            )

    async def async_wait_triggers(self) -> None:
        """Wait for running input-triggered pulses (tests, diagnostics)."""
        if self._trigger_tasks:
            await asyncio.gather(*self._trigger_tasks, return_exceptions=True)

    def shutdown(self) -> None:
        """Cancel running trigger tasks."""
        for task in self._trigger_tasks:
            task.cancel()

"""Watchdog for pulse and door opener channels (SPEC 6.3, F7).

Pure module (no Home Assistant imports). It only decides; the caller
switches the channel off, raises the repair issue and fires the event.

A pulse of the integration counts as running from the moment the command
is sent until pulse duration + polling interval + 1 s (F7). A channel that
is on while no pulse runs, or that is on longer than that limit, is a
violation and must be switched off immediately.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
import time
from typing import Final

GRACE_SECONDS: Final = 1.0


class ViolationReason(StrEnum):
    """Why the watchdog intervened."""

    NO_PULSE = "no_pulse"
    TOO_LONG = "too_long"


@dataclass(frozen=True, slots=True)
class WatchdogViolation:
    """A channel that must be switched off now."""

    channel: int
    on_duration: float
    """Seconds the channel has been seen on (0 on first sight)."""
    reason: ViolationReason


class PulseWatchdog:
    """Tracks pulses sent by the integration and the observed coil states."""

    def __init__(
        self,
        pulse_seconds: Mapping[int, float],
        scan_interval: float,
        *,
        grace: float = GRACE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Watch the channels in ``pulse_seconds`` (index -> pulse length)."""
        self._pulse_seconds = dict(pulse_seconds)
        self._scan_interval = scan_interval
        self._grace = grace
        self._clock = clock
        self._sent_at: dict[int, float] = {}
        self._on_since: dict[int, float] = {}

    @property
    def channels(self) -> tuple[int, ...]:
        """Return the watched channels."""
        return tuple(self._pulse_seconds)

    def limit(self, channel: int) -> float:
        """Return the maximum allowed on time of ``channel`` in seconds."""
        return self._pulse_seconds[channel] + self._scan_interval + self._grace

    def pulse_sent(self, channel: int) -> None:
        """Call immediately *before* sending a pulse command."""
        self._sent_at[channel] = self._clock()

    def pulse_failed(self, channel: int) -> None:
        """Call if the pulse command failed."""
        self._sent_at.pop(channel, None)

    def pulse_running(self, channel: int) -> bool:
        """Return True inside the pulse window of ``channel`` (F7)."""
        sent = self._sent_at.get(channel)
        return sent is not None and self._clock() - sent <= self.limit(channel)

    def evaluate(self, coils: Sequence[bool]) -> list[WatchdogViolation]:
        """Check one poll result; return the channels to switch off."""
        now = self._clock()
        violations: list[WatchdogViolation] = []
        for channel in self._pulse_seconds:
            if not coils[channel]:
                self._on_since.pop(channel, None)
                continue
            since = self._on_since.setdefault(channel, now)
            on_duration = now - since
            if not self.pulse_running(channel):
                violations.append(WatchdogViolation(channel, on_duration, ViolationReason.NO_PULSE))
            elif on_duration > self.limit(channel):
                violations.append(WatchdogViolation(channel, on_duration, ViolationReason.TOO_LONG))
        return violations

    def switched_off(self, channel: int) -> None:
        """Forget the on time after a successful force-off."""
        self._on_since.pop(channel, None)

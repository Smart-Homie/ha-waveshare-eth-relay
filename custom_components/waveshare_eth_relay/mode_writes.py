"""Rate limit for control mode writes (FC06), DECISIONS D-024.

The module stores control modes persistently. Several hundred writes in quick
succession made the real module lose its stored configuration
(docs/hardware-notes.md), so writes are spaced, never repeated blindly and
limited per channel and day. Pure logic, no I/O.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
import time
from typing import Final

MIN_GAP_S: Final = 1.0
"""Minimum time between two mode writes to the same module."""
COOLDOWN_S: Final = 60.0
"""Wait after a failed correction before the channel is written again."""
MAX_WRITES: Final = 10
"""Maximum mode writes per channel within the window."""
WINDOW_S: Final = 24 * 3600.0


class ModeWriteBudget:
    """Decides whether and when a control mode may be written.

    One instance belongs to one physical module and has to outlive reloads
    and setup retries of the config entry.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Create an unused budget."""
        self._clock = clock
        self._writes: dict[int, deque[float]] = defaultdict(deque)
        self._last_write: float | None = None
        self._blocked_until: dict[int, float] = {}

    def refusal(self, channel: int) -> str | None:
        """Return why the channel must not be written now, or None."""
        now = self._clock()
        writes = self._writes[channel]
        while writes and now - writes[0] >= WINDOW_S:
            writes.popleft()
        if len(writes) >= MAX_WRITES:
            return f"limit of {MAX_WRITES} control mode writes per day reached"
        remaining = self._blocked_until.get(channel, now) - now
        if remaining > 0:
            return f"last control mode write failed, next attempt in {remaining:.0f} s"
        return None

    def gap(self) -> float:
        """Return the seconds to wait before the next write to the module."""
        if self._last_write is None:
            return 0.0
        return max(0.0, self._last_write + MIN_GAP_S - self._clock())

    def written(self, channel: int) -> None:
        """Count a write; call it before sending (the answer may get lost)."""
        now = self._clock()
        self._writes[channel].append(now)
        self._last_write = now

    def failed(self, channel: int) -> None:
        """Block the channel for the cool-down time."""
        self._blocked_until[channel] = self._clock() + COOLDOWN_S

"""Interlock groups and implicit channel locks (SPEC 6.1, 6.2, F3).

Pure asyncio module (no Home Assistant imports).

* Every pulse/door opener channel has its own lock, held for the pulse
  duration (F3). A second pulse on the same channel waits for it, so a
  running pulse is never retriggered or extended.
* Every interlock group has a lock. A pulse holds it for duration + pause;
  a switch channel holds it while it is on.
* Locks are FIFO and are acquired in a fixed order (channel, then group),
  so waiting callers cannot deadlock.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

LOCK_TIMEOUT: Final = 10.0


class InterlockTimeout(Exception):
    """The channel or interlock group stayed busy for the whole timeout."""


class TimedLock:
    """FIFO lock that can be released immediately or after a delay."""

    def __init__(self) -> None:
        """Create a free lock."""
        self._busy = False
        self._waiters: deque[asyncio.Future[None]] = deque()
        self._handle: asyncio.TimerHandle | None = None

    @property
    def busy(self) -> bool:
        """Return True while the lock is held."""
        return self._busy

    def try_acquire(self) -> bool:
        """Acquire without waiting; False if held or others are waiting."""
        if self._busy or self._waiters:
            return False
        self._busy = True
        return True

    async def acquire(self) -> None:
        """Wait until the lock is ours (cancellation safe)."""
        if self.try_acquire():
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(future)
        try:
            await future
        except asyncio.CancelledError:
            if future.done() and not future.cancelled():
                # Ownership was handed over just before the cancellation.
                self.release()
            elif future in self._waiters:
                self._waiters.remove(future)
            raise

    def release(self) -> None:
        """Release now and hand the lock to the next waiter."""
        self._cancel_timer()
        if not self._busy:
            return
        while self._waiters:
            future = self._waiters.popleft()
            if not future.done():
                future.set_result(None)  # ownership passes, stays busy
                return
        self._busy = False

    def release_after(self, delay: float) -> None:
        """Release after ``delay`` seconds."""
        self._cancel_timer()
        self._handle = asyncio.get_running_loop().call_later(max(0.0, delay), self.release)

    def reset(self) -> None:
        """Cancel all waiters and timers and free the lock (shutdown)."""
        self._cancel_timer()
        while self._waiters:
            self._waiters.popleft().cancel()
        self._busy = False

    def _cancel_timer(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None


@dataclass(frozen=True, slots=True)
class LockSpec:
    """Interlock relevant configuration of one channel."""

    pulse: bool
    """Pulse or door opener channel (has an implicit channel lock)."""
    group: int | None = None
    """Interlock group 1-4, or None."""
    switch: bool = False
    """Switch channel."""


class PulseReservation:
    """Locks held for one pulse; commit after success, abort on failure."""

    def __init__(self, channel_lock: TimedLock, group_lock: TimedLock | None) -> None:
        """Hold the given (already acquired) locks."""
        self._channel_lock = channel_lock
        self._group_lock = group_lock
        self._done = False

    def commit(self, pulse_seconds: float, pause_seconds: float) -> None:
        """Keep the channel for the pulse, the group for pulse + pause."""
        if self._done:
            return
        self._done = True
        self._channel_lock.release_after(pulse_seconds)
        if self._group_lock is not None:
            self._group_lock.release_after(pulse_seconds + pause_seconds)

    def abort(self) -> None:
        """Release everything immediately (the pulse was not sent)."""
        if self._done:
            return
        self._done = True
        self._channel_lock.release()
        if self._group_lock is not None:
            self._group_lock.release()


class Interlock:
    """All locks of one config entry."""

    def __init__(self, specs: Mapping[int, LockSpec]) -> None:
        """Create the locks for the given channels (index -> spec)."""
        self._specs = dict(specs)
        self._channel_locks = {ch: TimedLock() for ch, spec in self._specs.items() if spec.pulse}
        groups = {spec.group for spec in self._specs.values() if spec.group is not None}
        self._group_locks = {group: TimedLock() for group in groups}
        self._switch_holding: set[int] = set()

    def _group_lock(self, channel: int) -> TimedLock | None:
        group = self._specs[channel].group
        return None if group is None else self._group_locks[group]

    # --------------------------------------------------------------- pulse

    def pulse_busy(self, channel: int) -> bool:
        """Return True while a pulse on ``channel`` holds its channel lock."""
        return self._channel_locks[channel].busy

    async def reserve_pulse(self, channel: int, wait: float = LOCK_TIMEOUT) -> PulseReservation:
        """Wait for the channel lock and the group lock (max ``wait`` s)."""
        if not self._specs[channel].pulse:
            raise ValueError(f"channel {channel} is not a pulse channel")
        channel_lock = self._channel_locks[channel]
        group_lock = self._group_lock(channel)
        acquired: list[TimedLock] = []
        try:
            async with asyncio.timeout(wait):
                await channel_lock.acquire()
                acquired.append(channel_lock)
                if group_lock is not None:
                    await group_lock.acquire()
                    acquired.append(group_lock)
        except TimeoutError as err:
            for lock in acquired:
                lock.release()
            raise InterlockTimeout(f"channel {channel + 1} or its group is busy") from err
        return PulseReservation(channel_lock, group_lock)

    # -------------------------------------------------------------- switch

    def switch_holds_group(self, channel: int) -> bool:
        """Return True if the switch currently holds its group."""
        return channel in self._switch_holding

    async def reserve_switch_on(self, channel: int, wait: float = LOCK_TIMEOUT) -> bool:
        """Before switching on: wait for the group (max ``wait`` s).

        Returns True if a group lock is now held for this switch (release it
        with :meth:`release_switch`), False if the channel has no group or
        already holds it.
        """
        group_lock = self._group_lock(channel)
        if group_lock is None or channel in self._switch_holding:
            return False
        try:
            async with asyncio.timeout(wait):
                await group_lock.acquire()
        except TimeoutError as err:
            raise InterlockTimeout(f"group of channel {channel + 1} is busy") from err
        self._switch_holding.add(channel)
        return True

    def claim_switch(self, channel: int) -> bool:
        """Hold the group of a switch found on, without waiting.

        Returns False if the group is held by someone else (conflict).
        """
        group_lock = self._group_lock(channel)
        if group_lock is None or channel in self._switch_holding:
            return True
        if group_lock.try_acquire():
            self._switch_holding.add(channel)
            return True
        return False

    def release_switch(self, channel: int) -> None:
        """Free the group of a switch that is off."""
        if channel in self._switch_holding:
            self._switch_holding.discard(channel)
            group_lock = self._group_lock(channel)
            assert group_lock is not None
            group_lock.release()

    # ------------------------------------------------------------ lifecycle

    def shutdown(self) -> None:
        """Cancel waiting callers and timers; free all locks."""
        self._switch_holding.clear()
        for lock in (*self._channel_locks.values(), *self._group_locks.values()):
            lock.reset()

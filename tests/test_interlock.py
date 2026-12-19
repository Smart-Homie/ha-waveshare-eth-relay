"""Interlock groups and channel locks (pure asyncio)."""

from __future__ import annotations

import asyncio
import random

import pytest

from custom_components.waveshare_eth_relay.interlock import (
    Interlock,
    InterlockTimeout,
    LockSpec,
    TimedLock,
)

# ------------------------------------------------------------------ TimedLock


async def test_timed_lock_basics() -> None:
    lock = TimedLock()
    assert not lock.busy
    assert lock.try_acquire()
    assert lock.busy
    assert not lock.try_acquire()
    lock.release()
    assert not lock.busy
    lock.release()  # releasing a free lock is a no-op
    assert not lock.busy


async def test_timed_lock_fifo_handover() -> None:
    lock = TimedLock()
    await lock.acquire()
    order: list[int] = []

    async def waiter(n: int) -> None:
        await lock.acquire()
        order.append(n)

    tasks = [asyncio.create_task(waiter(n)) for n in range(3)]
    await asyncio.sleep(0)
    assert not lock.try_acquire()  # waiters have priority
    for _ in range(3):
        lock.release()
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    assert order == [0, 1, 2]
    assert lock.busy
    lock.release()
    assert not lock.busy


async def test_timed_lock_release_after() -> None:
    lock = TimedLock()
    await lock.acquire()
    lock.release_after(0.05)
    lock.release_after(0.1)  # replaces the first timer
    await asyncio.sleep(0.07)
    assert lock.busy
    await asyncio.sleep(0.05)
    assert not lock.busy


async def test_timed_lock_cancelled_waiter_is_removed() -> None:
    lock = TimedLock()
    await lock.acquire()
    task = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    lock.release()
    assert not lock.busy


async def test_timed_lock_cancel_after_handover_releases() -> None:
    lock = TimedLock()
    await lock.acquire()
    task = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)
    lock.release()  # hands over to the waiter ...
    task.cancel()  # ... which is cancelled before it runs
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not lock.busy


async def test_timed_lock_reset_cancels_waiters() -> None:
    lock = TimedLock()
    await lock.acquire()
    lock.release_after(10)
    task = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)
    lock.reset()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not lock.busy


# ------------------------------------------------------------------ Interlock


def _interlock() -> Interlock:
    return Interlock(
        {
            0: LockSpec(pulse=True, group=1),
            1: LockSpec(pulse=True, group=1),
            2: LockSpec(pulse=True),
            3: LockSpec(pulse=False, group=1, switch=True),
            4: LockSpec(pulse=False, switch=True),
            5: LockSpec(pulse=False, group=2, switch=True),
            6: LockSpec(pulse=False, group=2, switch=True),
        }
    )


async def test_pulse_without_group_holds_channel_for_duration() -> None:
    interlock = _interlock()
    reservation = await interlock.reserve_pulse(2)
    assert interlock.pulse_busy(2)
    reservation.commit(0.05, 99.0)  # pause is irrelevant without a group
    await asyncio.sleep(0.07)
    assert not interlock.pulse_busy(2)


async def test_second_pulse_on_same_channel_waits() -> None:
    interlock = _interlock()
    first = await interlock.reserve_pulse(2)
    second = asyncio.create_task(interlock.reserve_pulse(2))
    await asyncio.sleep(0.02)
    assert not second.done()
    first.commit(0.05, 0)
    reservation = await asyncio.wait_for(second, 1)
    reservation.abort()
    assert not interlock.pulse_busy(2)


async def test_group_pulse_holds_group_for_duration_plus_pause() -> None:
    interlock = _interlock()
    first = await interlock.reserve_pulse(0)
    first.commit(0.05, 0.1)
    loop = asyncio.get_running_loop()
    start = loop.time()
    second = await interlock.reserve_pulse(1, wait=1)
    assert loop.time() - start >= 0.14
    assert not interlock.pulse_busy(0)  # channel free after the pulse
    second.abort()


async def test_pulse_timeout_releases_acquired_locks() -> None:
    interlock = _interlock()
    assert await interlock.reserve_switch_on(3)  # switch holds group 1
    with pytest.raises(InterlockTimeout):
        await interlock.reserve_pulse(0, wait=0.05)
    assert not interlock.pulse_busy(0)  # channel lock was released again
    interlock.release_switch(3)
    reservation = await interlock.reserve_pulse(0, wait=0.05)
    reservation.abort()


async def test_reservation_is_single_use() -> None:
    interlock = _interlock()
    reservation = await interlock.reserve_pulse(0)
    reservation.abort()
    reservation.commit(10, 10)  # ignored
    reservation.abort()
    assert not interlock.pulse_busy(0)
    again = await interlock.reserve_pulse(0, wait=0.01)
    again.commit(0.0, 0.0)
    again.abort()  # ignored after commit
    await asyncio.sleep(0.01)
    assert not interlock.pulse_busy(0)


async def test_reserve_pulse_rejects_switch_channel() -> None:
    with pytest.raises(ValueError):
        await _interlock().reserve_pulse(3)


async def test_switch_group_handling() -> None:
    interlock = _interlock()
    assert not await interlock.reserve_switch_on(4)  # no group
    assert await interlock.reserve_switch_on(5)
    assert interlock.switch_holds_group(5)
    assert not await interlock.reserve_switch_on(5)  # already holding
    with pytest.raises(InterlockTimeout):
        await interlock.reserve_switch_on(6, wait=0.05)
    assert not interlock.claim_switch(6)  # conflict
    assert interlock.claim_switch(5)  # already holding
    assert interlock.claim_switch(4)  # no group
    interlock.release_switch(5)
    interlock.release_switch(5)  # no-op
    assert interlock.claim_switch(6)
    assert interlock.switch_holds_group(6)


async def test_shutdown_cancels_waiters() -> None:
    interlock = _interlock()
    first = await interlock.reserve_pulse(0)
    first.commit(100, 100)
    waiting = asyncio.create_task(interlock.reserve_pulse(1))
    await asyncio.sleep(0)
    interlock.shutdown()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert not interlock.pulse_busy(0)


@pytest.mark.parametrize("seed", range(10))
async def test_never_two_channels_of_a_group_on(seed: int) -> None:
    """Randomised: pulses and a switch in group 1 never overlap."""
    interlock = _interlock()
    rng = random.Random(seed)
    on: set[int] = set()
    overlaps: list[set[int]] = []

    async def pulse(channel: int) -> None:
        reservation = await interlock.reserve_pulse(channel, wait=5)
        # The module switches on when it receives the command and off after
        # the duration; the controller commits afterwards with a margin.
        on.add(channel)
        if len(on) > 1:
            overlaps.append(set(on))
        duration = rng.uniform(0.001, 0.01)
        done = asyncio.Event()

        def _off() -> None:
            on.discard(channel)
            done.set()

        asyncio.get_running_loop().call_later(duration, _off)
        reservation.commit(duration + 0.002, rng.choice([0.0, rng.uniform(0, 0.005)]))
        await done.wait()

    async def switch() -> None:
        if await interlock.reserve_switch_on(3, wait=5):
            on.add(3)
            if len(on) > 1:
                overlaps.append(set(on))
            await asyncio.sleep(rng.uniform(0.001, 0.01))
            on.discard(3)
            interlock.release_switch(3)

    jobs = [pulse(rng.choice([0, 1])) if rng.random() < 0.8 else switch() for _ in range(60)]
    await asyncio.gather(*jobs)
    interlock.shutdown()
    assert overlaps == []

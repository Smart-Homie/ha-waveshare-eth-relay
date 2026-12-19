"""Watchdog decisions (pure)."""

from __future__ import annotations

from custom_components.waveshare_eth_relay.watchdog import PulseWatchdog, ViolationReason


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


OFF = [False] * 8


def _on(*channels: int) -> list[bool]:
    return [i in channels for i in range(8)]


def _watchdog(clock: Clock) -> PulseWatchdog:
    # channel 0: 0.5 s pulse, channel 2: 2 s pulse; interval 1 s; grace 1 s
    return PulseWatchdog({0: 0.5, 2: 2.0}, 1.0, clock=clock)


def test_limits_and_channels() -> None:
    watchdog = _watchdog(Clock())
    assert watchdog.channels == (0, 2)
    assert watchdog.limit(0) == 2.5
    assert watchdog.limit(2) == 4.0


def test_foreign_on_is_a_violation_immediately() -> None:
    clock = Clock()
    watchdog = _watchdog(clock)
    violations = watchdog.evaluate(_on(0))
    assert len(violations) == 1
    assert violations[0].channel == 0
    assert violations[0].reason is ViolationReason.NO_PULSE
    assert violations[0].on_duration == 0.0


def test_unwatched_channels_are_ignored() -> None:
    assert _watchdog(Clock()).evaluate(_on(1, 3, 7)) == []


def test_own_pulse_is_not_a_violation() -> None:
    clock = Clock()
    watchdog = _watchdog(clock)
    watchdog.pulse_sent(0)
    assert watchdog.pulse_running(0)
    for _ in range(9):  # polled every 0.25 s for 2.25 s
        assert watchdog.evaluate(_on(0)) == []
        clock.now += 0.25
    clock.now += 0.25  # 2.5 s: still inside the window (<=)
    assert watchdog.evaluate(_on(0)) == []


def test_on_after_pulse_window_is_a_violation() -> None:
    clock = Clock()
    watchdog = _watchdog(clock)
    watchdog.pulse_sent(0)
    clock.now += 0.5
    assert watchdog.evaluate(OFF) == []  # pulse ended normally
    clock.now += 2.01  # window: 0.5 + 1 + 1 = 2.5 s after sending
    assert not watchdog.pulse_running(0)
    violations = watchdog.evaluate(_on(0))
    assert [v.reason for v in violations] == [ViolationReason.NO_PULSE]


def test_channel_on_too_long_during_pulse() -> None:
    clock = Clock()
    watchdog = _watchdog(clock)
    watchdog.evaluate(_on(2))  # foreign on first (violation, but not switched off)
    clock.now += 1.0
    watchdog.pulse_sent(2)  # then a pulse inside the window
    clock.now += 3.5
    violations = watchdog.evaluate(_on(2))
    assert len(violations) == 1
    assert violations[0].reason is ViolationReason.TOO_LONG
    assert violations[0].on_duration == 4.5


def test_pulse_failed_and_switched_off() -> None:
    clock = Clock()
    watchdog = _watchdog(clock)
    watchdog.pulse_sent(0)
    watchdog.pulse_failed(0)
    assert not watchdog.pulse_running(0)
    assert watchdog.evaluate(_on(0))[0].on_duration == 0.0
    clock.now += 1.0
    assert watchdog.evaluate(_on(0))[0].on_duration == 1.0
    watchdog.switched_off(0)
    assert watchdog.evaluate(_on(0))[0].on_duration == 0.0
    watchdog.evaluate(OFF)
    clock.now += 5
    assert watchdog.evaluate(_on(0))[0].on_duration == 0.0

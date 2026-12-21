"""Rate limit for control mode writes (DECISIONS D-024)."""

from __future__ import annotations

import pytest

from custom_components.waveshare_eth_relay import mode_writes
from custom_components.waveshare_eth_relay.mode_writes import (
    COOLDOWN_S,
    MAX_WRITES,
    WINDOW_S,
    ModeWriteBudget,
)


class Clock:
    """Manual clock."""

    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_gap_applies_to_the_whole_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mode_writes, "MIN_GAP_S", 1.0)
    clock = Clock()
    budget = ModeWriteBudget(clock)
    assert budget.gap() == 0
    budget.written(0)
    clock.now += 0.25
    assert budget.gap() == pytest.approx(0.75)
    clock.now += 5
    assert budget.gap() == 0


def test_cooldown_after_failure_is_per_channel() -> None:
    clock = Clock()
    budget = ModeWriteBudget(clock)
    budget.failed(0)
    assert "next attempt in 60 s" in (budget.refusal(0) or "")
    assert budget.refusal(1) is None
    clock.now += COOLDOWN_S
    assert budget.refusal(0) is None


def test_daily_limit_uses_a_rolling_window() -> None:
    clock = Clock()
    budget = ModeWriteBudget(clock)
    for _ in range(MAX_WRITES):
        assert budget.refusal(0) is None
        budget.written(0)
        clock.now += 100
    assert "limit" in (budget.refusal(0) or "")
    assert budget.refusal(1) is None
    clock.now = 1000 + WINDOW_S
    assert budget.refusal(0) is None
    budget.written(0)
    assert budget.refusal(0) is not None

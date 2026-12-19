"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from custom_components.waveshare_eth_relay.guard import ChannelPolicy, ChannelUsage, Guard

from .simulator import SimulatedRelay


@pytest.fixture
async def sim(socket_enabled: None) -> AsyncIterator[SimulatedRelay]:
    """Start a simulated relay module on a free localhost port."""
    relay = SimulatedRelay()
    await relay.start()
    try:
        yield relay
    finally:
        await relay.stop()


def make_guard(*usages: ChannelUsage, ticks: int = 20) -> Guard:
    """Guard with the given usages for channels 1.. (rest disabled)."""
    policies = [ChannelPolicy(usage, ticks if usage.is_pulse else 0) for usage in usages]
    policies += [ChannelPolicy()] * (8 - len(policies))
    return Guard(policies)

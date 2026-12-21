"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from custom_components.waveshare_eth_relay import mode_writes
from custom_components.waveshare_eth_relay.guard import ChannelPolicy, ChannelUsage, Guard

from .simulator import SimulatedRelay


@pytest.fixture(autouse=True)
def no_mode_write_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not wait between control mode writes to the simulator."""
    monkeypatch.setattr(mode_writes, "MIN_GAP_S", 0.0)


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


# --- Home Assistant helpers -------------------------------------------------

from typing import Any  # noqa: E402

from homeassistant.const import CONF_HOST, CONF_PORT  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from pytest_homeassistant.common import MockConfigEntry  # noqa: E402

from custom_components.waveshare_eth_relay.const import CONF_DEVICE_NAME, DOMAIN  # noqa: E402
from custom_components.waveshare_eth_relay.model import (  # noqa: E402
    EntryConfig,
    channel_to_dict,
    default_channel,
    entry_to_options,
    input_to_dict,
)


def build_options(
    channels: dict[int, dict[str, Any]] | None = None,
    inputs: dict[int, dict[str, Any]] | None = None,
    groups: list[dict[str, Any]] | None = None,
    **general: Any,
) -> dict[str, Any]:
    """Options dict; channel/input keys are 1-based numbers."""
    options = entry_to_options(EntryConfig())
    for number, values in (channels or {}).items():
        options["channels"][number - 1] = {
            **channel_to_dict(default_channel(number - 1)),
            **values,
        }
    for number, values in (inputs or {}).items():
        options["inputs"][number - 1] = {**options["inputs"][number - 1], **values}
    if groups is not None:
        options["groups"] = groups
    options.update(general)
    return options


def make_entry(sim: SimulatedRelay, options: dict[str, Any] | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Relay",
        unique_id=sim.host,
        data={CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: "Relay"},
        options=options or build_options(),
    )


async def setup_entry(
    hass: HomeAssistant, sim: SimulatedRelay, options: dict[str, Any] | None = None
) -> MockConfigEntry:
    entry = make_entry(sim, options)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


__all__ = ["build_options", "input_to_dict", "make_entry", "make_guard", "setup_entry"]

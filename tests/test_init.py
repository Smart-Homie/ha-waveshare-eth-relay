"""Setup and unload of the integration."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .conftest import build_options, setup_entry
from .simulator import SimulatedRelay


async def test_setup_and_unload(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = await setup_entry(hass, sim)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("binary_sensor.relay_connection").state == "on"
    assert hass.states.get("sensor.relay_firmware").state == "V1.00"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_with_channels(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    options = build_options(
        channels={
            1: {"usage": "door_opener", "name": "Haustür", "duration": 0.5},
            2: {"usage": "switch", "name": "Licht"},
            3: {"usage": "pulse", "name": "Garage"},
        },
        inputs={1: {"enabled": True, "name": "Klingel", "device_type": "button"}},
    )
    await setup_entry(hass, sim, options)
    states = {s.entity_id: s.state for s in hass.states.async_all()}
    assert states["lock.relay_haustur"] == "locked"


async def test_setup_retries_when_module_unreachable(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    sim.add_fault("drop")
    entry = await setup_entry(hass, sim)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_rejects_invalid_options(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    options = build_options(channels={1: {"usage": "pulse", "trigger_input": 2}})
    entry = await setup_entry(hass, sim, options)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert sim.log == []


async def test_setup_rejects_old_home_assistant(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    with patch("custom_components.waveshare_eth_relay.HA_VERSION", "2026.11.9"):
        entry = await setup_entry(hass, sim)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert sim.log == []

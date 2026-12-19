"""Diagnostics must not contain the host."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant

from custom_components.waveshare_eth_relay.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import build_options, setup_entry
from .simulator import SimulatedRelay


async def test_diagnostics_masks_host(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    sim.coils[1] = True
    entry = await setup_entry(
        hass, sim, build_options(channels={2: {"usage": "switch", "name": "Licht"}})
    )
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["entry"]["data"]["host"] == "**REDACTED**"
    assert result["entry"]["data"]["port"] == sim.port
    assert sim.host not in json.dumps(result)
    assert result["firmware"] == "V1.00"
    assert result["state"]["coils"][1] is True
    assert result["communication"]["healthy"] is True
    assert result["entry"]["options"]["channels"][1]["name"] == "Licht"  # names are kept

"""Entities against the simulated module."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.waveshare_eth_relay.const import DOMAIN

from .conftest import build_options, setup_entry
from .simulator import SimulatedRelay

OPTIONS = build_options(
    channels={
        1: {"usage": "door_opener", "name": "Haustür", "duration": 0.3},
        2: {"usage": "switch", "name": "Licht"},
        3: {"usage": "pulse", "name": "Garage", "duration": 0.2},
        4: {"usage": "switch", "name": "Gekoppelt", "coupling": 1},
    },
    inputs={
        1: {"enabled": True, "name": "Klingel", "device_type": "button"},
        2: {"enabled": True, "name": "Fenster", "device_type": "window", "inverted": True},
    },
)


@pytest.fixture
async def entry(hass: HomeAssistant, sim: SimulatedRelay) -> MockConfigEntry:
    entry = await setup_entry(hass, sim, OPTIONS)
    assert sim.modes[3] == 1  # start-up safety applied the linkage mode of channel 4
    sim.log.clear()
    return entry


async def _tick(hass: HomeAssistant, seconds: float = 1.1) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


# ----------------------------------------------------------------- creation


async def test_entities_per_usage(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    registry = er.async_get(hass)
    ids = {e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert {
        "button.relay_haustur",
        "lock.relay_haustur",
        "button.relay_garage",
        "switch.relay_licht",
        "binary_sensor.relay_haustur_state",
        "binary_sensor.relay_licht_state",
        "binary_sensor.relay_garage_state",
        "binary_sensor.relay_gekoppelt_state",
        "binary_sensor.relay_klingel",
        "binary_sensor.relay_fenster",
        "event.relay_klingel",
        "event.relay_fenster",
        "binary_sensor.relay_connection",
        "sensor.relay_firmware",
        "sensor.relay_communication_errors",
    } <= ids
    assert "lock.relay_garage" not in ids  # pulse: button only
    assert "switch.relay_haustur" not in ids  # never a switch for a door opener
    assert "switch.relay_gekoppelt" not in ids  # linkage: no switch entity (F1)
    for platform in ("button", "lock", "switch"):
        assert not any(i.startswith(f"{platform}.relay_relais") for i in ids)


async def test_unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    registry = er.async_get(hass)
    assert registry.async_get("lock.relay_haustur").unique_id == f"{entry.entry_id}_lock_1"
    assert registry.async_get("button.relay_garage").unique_id == f"{entry.entry_id}_button_3"
    assert registry.async_get("switch.relay_licht").unique_id == f"{entry.entry_id}_switch_2"
    assert (
        registry.async_get("binary_sensor.relay_connection").unique_id
        == f"{entry.entry_id}_connectivity_0"
    )


async def test_device_info(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert device.identifiers == {(DOMAIN, entry.entry_id)}
    assert device.manufacturer == "Waveshare"
    assert device.model == "Modbus POE ETH Relay (C)"
    assert device.sw_version == "V1.00"
    assert device.configuration_url == f"http://{sim.host}"


# -------------------------------------------------------------------- pulse


async def test_button_sends_pulse_with_ticks(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_garage"}, True)
    writes = sim.writes
    assert len(writes) == 1
    assert (writes[0].function, writes[0].address, writes[0].value) == (0x05, 0x0202, 2)
    assert sim.coils[2]
    assert entry.runtime_data.coordinator.update_interval == timedelta(seconds=0.25)


async def test_lock_open_and_state(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    assert _state(hass, "lock.relay_haustur") == "locked"
    await hass.services.async_call("lock", "open", {"entity_id": "lock.relay_haustur"}, True)
    assert (sim.writes[-1].address, sim.writes[-1].value) == (0x0200, 3)
    assert _state(hass, "lock.relay_haustur") == "open"
    await _tick(hass, 0.5)
    assert _state(hass, "lock.relay_haustur") == "locked"


@pytest.mark.parametrize("service", ["lock", "unlock"])
async def test_lock_unlock_not_supported(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay, service: str
) -> None:
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("lock", service, {"entity_id": "lock.relay_haustur"}, True)
    assert err.value.translation_key == "lock_not_supported"
    assert sim.writes == []


async def test_pulse_failure_raises_and_counts(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    sim.add_fault("drop", function=0x05)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.relay_haustur"}, True
        )
    assert err.value.translation_key == "pulse_failed"
    assert _state(hass, "lock.relay_haustur") == "locked"
    assert entry.runtime_data.coordinator.error_count >= 1
    errors = hass.states.get("sensor.relay_communication_errors")
    assert int(errors.state) >= 1
    assert errors.attributes["last_error"]


# ------------------------------------------------------------------- switch


async def test_switch_on_off(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    assert _state(hass, "switch.relay_licht") == STATE_OFF
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.relay_licht"}, True)
    assert sim.coils[1]
    await hass.async_block_till_done()
    assert _state(hass, "switch.relay_licht") == STATE_ON
    assert _state(hass, "binary_sensor.relay_licht_state") == STATE_ON
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.relay_licht"}, True)
    assert not sim.coils[1]
    assert [(w.address, w.value) for w in sim.writes] == [(1, 0xFF00), (1, 0)]


async def test_switch_failure(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    sim.add_fault("exception", 4, function=0x05)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.relay_licht"}, True
        )
    assert err.value.translation_key == "switch_failed"


# ------------------------------------------------------------------- inputs


async def test_input_sensor_and_inversion(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    assert _state(hass, "binary_sensor.relay_klingel") == STATE_OFF
    assert _state(hass, "binary_sensor.relay_fenster") == STATE_ON  # inverted
    fenster = hass.states.get("binary_sensor.relay_fenster")
    assert fenster.attributes["device_class"] == "window"
    assert "device_class" not in hass.states.get("binary_sensor.relay_klingel").attributes
    sim.inputs[0] = True
    sim.inputs[1] = True
    await _poll(hass, entry)
    assert _state(hass, "binary_sensor.relay_klingel") == STATE_ON
    assert _state(hass, "binary_sensor.relay_fenster") == STATE_OFF


async def test_input_events(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    assert _state(hass, "event.relay_klingel") == "unknown"  # no event at start
    assert hass.states.get("event.relay_klingel").attributes["device_class"] == "button"
    sim.inputs[0] = True
    await _poll(hass, entry)
    assert hass.states.get("event.relay_klingel").attributes["event_type"] == "pressed"
    sim.inputs[0] = False
    await _poll(hass, entry)
    assert hass.states.get("event.relay_klingel").attributes["event_type"] == "released"
    # inverted input: physical on -> released
    sim.inputs[1] = True
    await _poll(hass, entry)
    assert hass.states.get("event.relay_fenster").attributes["event_type"] == "released"


# -------------------------------------------------------------- diagnostics


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_control_mode_sensor(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    options = build_options(
        channels={
            1: {"usage": "door_opener", "name": "Haustür"},
            2: {"usage": "switch", "name": "Licht", "coupling": 2},
        }
    )
    entry = await setup_entry(hass, sim, options)
    assert sim.modes[1] == 2
    assert _state(hass, "sensor.relay_licht_control_mode") == "toggle"
    assert _state(hass, "sensor.relay_haustur_control_mode") == "normal"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_control_mode_sensor_disabled_by_default(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entity = er.async_get(hass).async_get("sensor.relay_licht_control_mode")
    assert entity is not None
    assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_unavailable_after_three_failures(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    coordinator = entry.runtime_data.coordinator
    for fault in range(3):
        sim.add_fault("exception", 4)
        await _poll(hass, entry)
        assert coordinator.consecutive_failures == fault + 1
        assert _state(hass, "binary_sensor.relay_connection") == STATE_OFF
        expected = STATE_UNAVAILABLE if fault == 2 else STATE_OFF
        assert _state(hass, "switch.relay_licht") == expected, fault
    assert _state(hass, "lock.relay_haustur") == STATE_UNAVAILABLE
    assert _state(hass, "binary_sensor.relay_connection") == STATE_OFF  # always available
    assert _state(hass, "sensor.relay_communication_errors") == "3"
    await _poll(hass, entry)
    assert _state(hass, "switch.relay_licht") == STATE_OFF
    assert _state(hass, "binary_sensor.relay_connection") == STATE_ON


async def test_fast_poll_returns_to_normal(
    hass: HomeAssistant, entry: MockConfigEntry, sim: SimulatedRelay
) -> None:
    coordinator = entry.runtime_data.coordinator
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_garage"}, True)
    assert coordinator.update_interval == timedelta(seconds=0.25)
    await asyncio.sleep(1.3)  # pulse 0.2 s + 1 s
    await _poll(hass, entry)
    assert coordinator.update_interval == timedelta(seconds=1)

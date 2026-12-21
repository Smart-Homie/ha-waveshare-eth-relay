"""Safety functions with Home Assistant (SPEC 6.1-6.5, F3-F7)."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import patch

from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.waveshare_eth_relay import MODE_BUDGETS
from custom_components.waveshare_eth_relay.client import RelayClient
from custom_components.waveshare_eth_relay.const import DOMAIN, EVENT_WATCHDOG
from custom_components.waveshare_eth_relay.protocol import ControlMode
from custom_components.waveshare_eth_relay.repairs import async_create_fix_flow

from .conftest import build_options, setup_entry
from .simulator import SimulatedRelay

CONTROLLER = "custom_components.waveshare_eth_relay.controller"


def _issue(hass: HomeAssistant, issue_id: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


def _mode_writes(sim: SimulatedRelay) -> int:
    return len([w for w in sim.writes if w.function == 0x06])


async def _poll(hass: HomeAssistant, entry: MockConfigEntry, *, modes: bool = False) -> None:
    coordinator = entry.runtime_data.coordinator
    if modes:
        coordinator.invalidate_modes()
    await coordinator.async_refresh()
    await entry.runtime_data.safety.async_wait_triggers()
    await hass.async_block_till_done()


def _coil_writes(sim: SimulatedRelay) -> list[tuple[int, int]]:
    return [(w.address, w.value) for w in sim.writes if w.function == 0x05]


# ------------------------------------------------------------ start-up safety


async def test_startup_switches_pulse_channels_off(
    hass: HomeAssistant, sim: SimulatedRelay, caplog: pytest.LogCaptureFixture
) -> None:
    sim.coils[0] = True  # door opener on
    sim.coils[1] = True  # switch on: stays on
    sim.coils[2] = True  # pulse on
    options = build_options(
        channels={
            1: {"usage": "door_opener"},
            2: {"usage": "switch"},
            3: {"usage": "pulse"},
        }
    )
    entry = await setup_entry(hass, sim, options)
    assert entry.state is ConfigEntryState.LOADED
    assert sim.coils == [False, True, False, False, False, False, False, False]
    assert (0x0000, 0x0000) in _coil_writes(sim)
    assert (0x0002, 0x0000) in _coil_writes(sim)
    assert (0x0001, 0x0000) not in _coil_writes(sim)
    assert "was on at start-up" in caplog.text


async def test_startup_sets_and_verifies_modes(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    sim.modes[:4] = [2, 3, 0, 1]
    options = build_options(
        channels={
            1: {"usage": "pulse"},
            2: {"usage": "switch", "coupling": 2},
            3: {"usage": "switch", "coupling": 3},
            # channel 4 disabled: left alone (F5)
        }
    )
    entry = await setup_entry(hass, sim, options)
    assert entry.state is ConfigEntryState.LOADED
    assert sim.modes[:4] == [0, 2, 3, 1]
    mode_writes = [(w.address, w.value) for w in sim.writes if w.function == 0x06]
    assert mode_writes == [(0x1000, 0), (0x1001, 2), (0x1002, 3)]


async def test_startup_linkage_pulse_channel_is_switched_off(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    """In linkage mode "off" is ignored; it is repeated after the mode fix."""
    sim.modes[0] = 1
    sim.inputs[0] = True
    sim.coils[0] = True
    entry = await setup_entry(hass, sim, build_options(channels={1: {"usage": "door_opener"}}))
    assert entry.state is ConfigEntryState.LOADED
    assert sim.modes[0] == 0
    assert not sim.coils[0]


async def test_startup_fails_if_channel_cannot_be_switched_off(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    sim.coils[0] = True
    sim.stuck.add(0)
    entry = await setup_entry(hass, sim, build_options(channels={1: {"usage": "door_opener"}}))
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get("lock.relay_relais_1") is None


async def test_startup_fails_if_mode_cannot_be_set(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    sim.modes[0] = 2
    sim.mode_locked.add(0)
    entry = await setup_entry(hass, sim, build_options(channels={1: {"usage": "pulse"}}))
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _mode_writes(sim) == 2

    # Setup retries within the cool-down must not write again (D-024).
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _mode_writes(sim) == 2


@pytest.mark.parametrize("function", [0x06, 0x03])
async def test_startup_lost_answer_is_read_back_not_rewritten(
    hass: HomeAssistant, sim: SimulatedRelay, function: int
) -> None:
    """The module executes the write, but the answer or the next read is lost."""
    sim.modes[0] = 2
    options = build_options(channels={1: {"usage": "pulse"}})
    write = RelayClient.set_control_mode

    async def lossy(client: RelayClient, channel: int, mode: ControlMode) -> None:
        sim.add_fault("drop", function=function)
        await write(client, channel, mode)

    with (
        patch.object(RelayClient, "set_control_mode", lossy),
        patch("custom_components.waveshare_eth_relay.client.REQUEST_TIMEOUT", 0.2),
    ):
        entry = await setup_entry(hass, sim, options)
    assert entry.state is ConfigEntryState.LOADED
    assert sim.modes[0] == 0
    assert _mode_writes(sim) == 1


async def test_startup_fails_on_communication_error(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    sim.add_fault("drop", function=0x05)
    sim.coils[0] = True
    entry = await setup_entry(hass, sim, build_options(channels={1: {"usage": "pulse"}}))
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_disabled_channel_not_idle_creates_warning(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    sim.coils[5] = True
    sim.modes[6] = 2
    entry = await setup_entry(hass, sim)
    assert sim.writes == []  # disabled channels are never touched
    issue = _issue(hass, f"disabled_channel_{entry.entry_id}_6")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders == {"channel": "6", "on": "True", "mode": "normal"}
    assert _issue(hass, f"disabled_channel_{entry.entry_id}_7") is not None
    assert _issue(hass, f"disabled_channel_{entry.entry_id}_5") is None
    # resolved externally -> issue removed at the next 30 s check
    sim.coils[5] = False
    sim.modes[6] = 0
    await _poll(hass, entry, modes=True)
    assert _issue(hass, f"disabled_channel_{entry.entry_id}_6") is None
    assert _issue(hass, f"disabled_channel_{entry.entry_id}_7") is None
    assert sim.writes == []


async def test_group_conflict_at_startup(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    sim.coils[0] = sim.coils[1] = sim.coils[2] = True
    options = build_options(
        channels={
            1: {"usage": "switch", "group": 1},
            2: {"usage": "switch", "group": 1},
            3: {"usage": "switch", "group": 2},
        }
    )
    entry = await setup_entry(hass, sim, options)
    assert sim.coils[:3] == [False, False, True]
    issue = _issue(hass, f"group_conflict_{entry.entry_id}_1")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders == {"group": "1", "channels": "1, 2"}
    assert _issue(hass, f"group_conflict_{entry.entry_id}_2") is None


# ------------------------------------------------------------------ watchdog


DOOR = build_options(
    channels={
        1: {"usage": "door_opener", "name": "Haustür", "duration": 0.3},
        2: {"usage": "pulse", "name": "Garage", "duration": 0.2},
    }
)


@pytest.fixture
async def door(hass: HomeAssistant, sim: SimulatedRelay) -> MockConfigEntry:
    entry = await setup_entry(hass, sim, DOOR)
    sim.log.clear()
    return entry


async def test_watchdog_switches_off_foreign_on(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    events: list[Event[Any]] = async_capture_events(hass, EVENT_WATCHDOG)
    sim.external_switch_on(0)
    await _poll(hass, door)
    assert not sim.coils[0]
    assert _coil_writes(sim) == [(0x0000, 0x0000)]
    issue = _issue(hass, f"watchdog_{door.entry_id}_1")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.ERROR
    assert issue.is_fixable
    assert issue.translation_placeholders["name"] == "Haustür"
    assert len(events) == 1
    assert events[0].data == {
        "entry_id": door.entry_id,
        "channel": 1,
        "name": "Haustür",
        "on_duration": 0.0,
    }


async def test_watchdog_ignores_own_pulse(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    events = async_capture_events(hass, EVENT_WATCHDOG)
    await hass.services.async_call("lock", "open", {"entity_id": "lock.relay_haustur"}, True)
    assert sim.coils[0]
    await _poll(hass, door)
    await asyncio.sleep(0.4)
    await _poll(hass, door)
    assert not sim.coils[0]
    assert events == []
    assert _coil_writes(sim) == [(0x0200, 3)]


async def test_watchdog_force_off_failure_is_reported(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    sim.external_switch_on(1)
    sim.stuck.add(1)  # relay does not react ...
    sim.add_fault("exception", 4, function=0x05)  # ... and the module reports an error
    await _poll(hass, door)
    assert sim.coils[1]
    assert _issue(hass, f"watchdog_{door.entry_id}_2") is not None  # visible anyway
    assert door.runtime_data.coordinator.error_count >= 1
    sim.stuck.clear()
    await _poll(hass, door)  # next poll tries again
    assert not sim.coils[1]


async def test_watchdog_repair_flow_confirms(hass: HomeAssistant, door: MockConfigEntry) -> None:
    flow = await async_create_fix_flow(hass, f"watchdog_{door.entry_id}_1", None)
    assert isinstance(flow, ConfirmRepairFlow)


# ---------------------------------------------------------------- mode drift


async def test_mode_drift_is_corrected(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    sim.modes[0] = 1  # someone set linkage on the door opener
    await _poll(hass, door)  # modes are only read every 30 s
    assert sim.modes[0] == 1
    await _poll(hass, door, modes=True)
    assert sim.modes[0] == 0
    issue = _issue(hass, f"mode_drift_{door.entry_id}_1")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.ERROR  # pulse channel
    assert issue.translation_placeholders["found"] == "linkage"
    assert issue.translation_placeholders["expected"] == "normal"


async def test_mode_drift_on_switch_is_warning(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = await setup_entry(
        hass, sim, build_options(channels={2: {"usage": "switch", "coupling": 2}})
    )
    sim.modes[1] = 0
    await _poll(hass, entry, modes=True)
    assert sim.modes[1] == 2
    issue = _issue(hass, f"mode_drift_{entry.entry_id}_2")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING


async def test_mode_drift_correction_failure_waits_for_cooldown(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    before = _mode_writes(sim)
    sim.modes[0] = sim.modes[1] = 3
    sim.mode_locked.add(0)
    await _poll(hass, door, modes=True)
    # one attempt, and the other channel is left for the next check
    assert _mode_writes(sim) == before + 1
    assert _issue(hass, f"mode_drift_{door.entry_id}_1") is not None
    assert _issue(hass, f"mode_drift_{door.entry_id}_2") is not None

    sim.mode_locked.clear()
    for _ in range(5):
        await _poll(hass, door, modes=True)
    assert _mode_writes(sim) == before + 1  # still cooling down

    (budget,) = hass.data[MODE_BUDGETS].values()
    with patch.object(budget, "_clock", lambda: time.monotonic() + 61):
        await _poll(hass, door, modes=True)
    assert sim.modes[:2] == [0, 0]


async def test_mode_drift_by_foreign_client_is_limited(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    """A client that keeps changing the mode cannot wear out the module."""
    before = _mode_writes(sim)
    for _ in range(15):
        sim.modes[0] = 2
        await _poll(hass, door, modes=True)
    assert _mode_writes(sim) - before <= 10


# ---------------------------------------------------------------- interlock


GROUP = build_options(
    channels={
        1: {"usage": "door_opener", "name": "Tür A", "duration": 0.2, "group": 1},
        2: {"usage": "door_opener", "name": "Tür B", "duration": 0.2, "group": 1},
        3: {"usage": "switch", "name": "Licht", "group": 2},
        4: {"usage": "pulse", "name": "Summer", "duration": 0.2, "group": 2},
    },
    groups=[{"pause": 0.2}, {"pause": 0.0}, {"pause": 1.0}, {"pause": 1.0}],
)


async def _watch_coils(sim: SimulatedRelay, seconds: float) -> list[list[bool]]:
    samples: list[list[bool]] = []
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while loop.time() < end:
        samples.append(list(sim.coils))
        await asyncio.sleep(0.005)
    return samples


async def test_group_pulses_never_overlap(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    await setup_entry(hass, sim, GROUP)
    loop = asyncio.get_running_loop()
    start = loop.time()
    watcher = asyncio.create_task(_watch_coils(sim, 1.2))
    await asyncio.gather(
        hass.services.async_call("button", "press", {"entity_id": "button.relay_tur_a"}, True),
        hass.services.async_call("button", "press", {"entity_id": "button.relay_tur_b"}, True),
    )
    samples = await watcher
    assert not any(s[0] and s[1] for s in samples)
    pulses = [w for w in sim.writes if w.function == 0x05 and w.address >= 0x0200]
    assert [w.address for w in pulses] == [0x0200, 0x0201]
    gap = pulses[1].rx_time - pulses[0].rx_time
    assert gap >= 0.2 + 0.1 + 0.2 - 0.02  # pulse + margin + pause
    assert loop.time() - start < 2


async def test_same_channel_twice_is_not_extended(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    await setup_entry(hass, sim, GROUP)
    await asyncio.gather(
        *(
            hass.services.async_call("button", "press", {"entity_id": "button.relay_tur_a"}, True)
            for _ in range(2)
        )
    )
    assert sim.flash_restarts == 0
    pulses = [w for w in sim.writes if w.address == 0x0200]
    assert len(pulses) == 2
    assert pulses[1].rx_time - pulses[0].rx_time >= 0.2


async def test_switch_on_blocks_group_and_times_out(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    await setup_entry(hass, sim, GROUP)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.relay_licht"}, True)
    assert sim.coils[2]
    with patch(f"{CONTROLLER}.LOCK_TIMEOUT_S", 0.2), pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.relay_summer"}, True
        )
    assert err.value.translation_key == "lock_busy"
    assert not sim.coils[3]
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.relay_licht"}, True)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    assert sim.coils[3]


async def test_switch_waits_for_group_pulse(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    await setup_entry(hass, sim, GROUP)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    watcher = asyncio.create_task(_watch_coils(sim, 0.6))
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.relay_licht"}, True)
    samples = await watcher
    assert sim.coils[2]
    assert not any(s[2] and s[3] for s in samples)


async def test_foreign_switch_on_in_busy_group_is_switched_off(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    entry = await setup_entry(hass, sim, GROUP)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.relay_licht"}, True)
    options = entry.runtime_data
    assert options.controller.switch_pending(2) is False
    # another client switches channel 3 off and on again while a pulse holds group 2
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.relay_licht"}, True)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    sim.external_switch_on(2)
    await _poll(hass, entry)
    assert not sim.coils[2]
    issue = _issue(hass, f"group_conflict_{entry.entry_id}_2")
    assert issue is not None
    assert issue.translation_placeholders["channels"] == "3, 4"


async def test_switch_turned_off_externally_frees_group(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    entry = await setup_entry(hass, sim, GROUP)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.relay_licht"}, True)
    sim.coils[2] = False  # switched off by someone else
    await _poll(hass, entry)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    assert sim.coils[3]


async def test_failed_switch_on_frees_group(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    await setup_entry(hass, sim, GROUP)
    sim.add_fault("exception", 4, function=0x05)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.relay_licht"}, True
        )
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    assert sim.coils[3]


async def test_failed_pulse_frees_locks(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = await setup_entry(hass, sim, GROUP)
    sim.add_fault("exception", 4, function=0x05)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": "button.relay_tur_a"}, True)
    assert not entry.runtime_data.controller.pulse_busy(0)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_tur_b"}, True)
    assert sim.coils[1]


# ------------------------------------------------------------ input triggers


TRIGGER = build_options(
    channels={
        1: {"usage": "door_opener", "name": "Tür", "duration": 0.3, "trigger_input": 1},
        2: {
            "usage": "pulse",
            "name": "Gong",
            "duration": 0.2,
            "trigger_input": 2,
            "trigger_edge": "falling",
        },
    },
    inputs={1: {"enabled": True, "name": "Taster"}, 2: {"enabled": True, "inverted": True}},
)


@pytest.fixture
async def trigger(hass: HomeAssistant, sim: SimulatedRelay) -> MockConfigEntry:
    entry = await setup_entry(hass, sim, TRIGGER)
    sim.log.clear()
    return entry


async def test_rising_edge_triggers_pulse(
    hass: HomeAssistant, trigger: MockConfigEntry, sim: SimulatedRelay
) -> None:
    sim.inputs[0] = True
    await _poll(hass, trigger)
    assert _coil_writes(sim) == [(0x0200, 3)]
    sim.inputs[0] = False  # falling edge: not configured
    await _poll(hass, trigger)
    assert len(_coil_writes(sim)) == 1


async def test_edges_during_pulse_are_dropped(
    hass: HomeAssistant, trigger: MockConfigEntry, sim: SimulatedRelay
) -> None:
    for value in (True, False, True, False, True):
        sim.inputs[0] = value
        await _poll(hass, trigger)
    assert _coil_writes(sim) == [(0x0200, 3)]  # F4: one pulse only
    await asyncio.sleep(0.45)
    sim.inputs[0] = False
    await _poll(hass, trigger)
    sim.inputs[0] = True
    await _poll(hass, trigger)
    assert _coil_writes(sim) == [(0x0200, 3), (0x0200, 3)]


async def test_falling_edge_after_inversion(
    hass: HomeAssistant, trigger: MockConfigEntry, sim: SimulatedRelay
) -> None:
    # input 2 is inverted: physical off = active; physical on = inactive (falling)
    sim.inputs[1] = True
    await _poll(hass, trigger)
    assert _coil_writes(sim) == [(0x0201, 2)]
    sim.inputs[1] = False
    await _poll(hass, trigger)
    assert len(_coil_writes(sim)) == 1


async def test_no_trigger_on_first_poll(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    sim.inputs[0] = True
    entry = await setup_entry(hass, sim, TRIGGER)
    await _poll(hass, entry)
    assert _coil_writes(sim) == []


async def test_triggered_pulse_failure_is_logged(
    hass: HomeAssistant,
    trigger: MockConfigEntry,
    sim: SimulatedRelay,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sim.add_fault("exception", 4, function=0x05)
    sim.inputs[0] = True
    await _poll(hass, trigger)
    assert "triggered by input failed" in caplog.text


# ------------------------------------------------------------------ reconnect


async def test_reconnect_after_connection_loss(
    hass: HomeAssistant, door: MockConfigEntry, sim: SimulatedRelay
) -> None:
    await sim.drop_connections()
    await asyncio.sleep(0.05)
    await _poll(hass, door)
    assert hass.states.get("binary_sensor.relay_connection").state == "off"
    assert hass.states.get("lock.relay_haustur").state == "locked"  # 1 failure: still available
    await asyncio.sleep(1.05)  # first backoff step
    await _poll(hass, door)
    assert hass.states.get("binary_sensor.relay_connection").state == "on"
    assert sim.connections == 2
    await hass.services.async_call("lock", "open", {"entity_id": "lock.relay_haustur"}, True)
    assert sim.coils[0]


async def test_switch_on_times_out_while_group_pulse_runs(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    options = build_options(
        channels={
            3: {"usage": "switch", "name": "Licht", "group": 2},
            4: {"usage": "pulse", "name": "Summer", "duration": 1.0, "group": 2},
        }
    )
    await setup_entry(hass, sim, options)
    await hass.services.async_call("button", "press", {"entity_id": "button.relay_summer"}, True)
    with patch(f"{CONTROLLER}.LOCK_TIMEOUT_S", 0.1), pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.relay_licht"}, True
        )
    assert err.value.translation_key == "lock_busy"
    assert not sim.coils[2]
    assert not [w for w in sim.writes if w.address == 2 and w.value == 0xFF00]

"""Config flow, reconfigure flow and options flow."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.waveshare_eth_relay.const import CONF_DEVICE_NAME, DOMAIN
from custom_components.waveshare_eth_relay.model import entry_from_options

from .conftest import build_options, make_entry, setup_entry
from .simulator import SimulatedRelay

FLOW = "custom_components.waveshare_eth_relay.config_flow"

# ------------------------------------------------------------------ user step


async def _start(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def test_user_flow_success(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: "Tür"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Tür"
    assert result["data"] == {CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: "Tür"}
    assert result["result"].unique_id == sim.host
    config = entry_from_options(result["options"])
    assert all(not c.active for c in config.channels)
    assert sim.writes == []  # setting up never writes (all channels disabled)


async def test_user_flow_cannot_connect(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    port = sim.port
    await sim.stop()
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: port, CONF_DEVICE_NAME: "x"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_invalid_response(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    sim.add_fault("exception", 1)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: "x"}
    )
    assert result["errors"] == {"base": "invalid_response"}
    # retry succeeds
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Waveshare ETH Relay"


async def test_user_flow_already_configured(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    make_entry(sim).add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: sim.port, CONF_DEVICE_NAME: "x"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# -------------------------------------------------------------- reconfigure


async def test_reconfigure_changes_host_and_unique_id(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    entry = make_entry(sim)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    with (
        patch(f"{FLOW}.async_read_firmware", return_value=100) as read,
        patch.object(hass.config_entries, "async_schedule_reload") as reload,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: " 192.0.2.7 ", CONF_PORT: 4197}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    read.assert_awaited_once_with("192.0.2.7", 4197)
    reload.assert_called_once_with(entry.entry_id)
    assert entry.unique_id == "192.0.2.7"
    assert entry.data[CONF_HOST] == "192.0.2.7"
    assert entry.data[CONF_PORT] == 4197
    assert entry.data[CONF_DEVICE_NAME] == "Relay"


async def test_reconfigure_same_host_new_port(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = make_entry(sim)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: sim.port}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reconfigure_host_already_configured(
    hass: HomeAssistant, sim: SimulatedRelay
) -> None:
    entry = make_entry(sim)
    entry.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, unique_id="10.0.0.9", data={CONF_HOST: "10.0.0.9"}).add_to_hass(
        hass
    )
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.9", CONF_PORT: 4196}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.unique_id == sim.host


async def test_reconfigure_cannot_connect(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = make_entry(sim)
    entry.add_to_hass(hass)
    port = sim.port
    await sim.stop()
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: sim.host, CONF_PORT: port}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


# ------------------------------------------------------------------ options


async def _options(hass: HomeAssistant, entry: MockConfigEntry, menu: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": menu}
    )


async def _channel_form(hass: HomeAssistant, entry: MockConfigEntry, number: int) -> dict[str, Any]:
    result = await _options(hass, entry, "channel_select")
    assert result["step_id"] == "channel_select"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"channel": str(number)}
    )
    assert result["step_id"] == "channel"
    return result


def _channel_input(**overrides: Any) -> dict[str, Any]:
    values = {
        "name": "Kanal",
        "usage": "pulse",
        "duration": 1.0,
        "group": "0",
        "trigger_input": "0",
        "trigger_edge": "rising",
        "coupling": "normal",
    }
    values.update(overrides)
    return values


@pytest.fixture
async def entry(hass: HomeAssistant, sim: SimulatedRelay) -> MockConfigEntry:
    return await setup_entry(hass, sim)


async def test_options_general(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _options(hass, entry, "general")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 0.5}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry_from_options(entry.options).scan_interval == 0.5
    assert entry.runtime_data.config.scan_interval == 0.5  # reloaded


async def test_options_door_opener(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _channel_form(hass, entry, 1)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _channel_input(name="Haustür", usage="door_opener", duration=0.84)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    channel = entry_from_options(entry.options).channels[0]
    assert channel.name == "Haustür"
    assert channel.duration == 0.8
    assert channel.ticks == 8
    assert hass.states.get("lock.relay_haustur") is not None


async def test_options_switch_requires_confirmation(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await _channel_form(hass, entry, 2)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _channel_input(name="Licht", usage="switch")
    )
    assert result["step_id"] == "confirm_switch"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": False}
    )
    assert result["errors"] == {"confirm": "confirm_required"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry_from_options(entry.options).channels[1].usage == "switch"

    # editing an existing switch channel does not ask again
    result = await _channel_form(hass, entry, 2)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _channel_input(name="Licht 2", usage="switch", coupling="toggle")
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_options_long_door_opener_requires_confirmation(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await _channel_form(hass, entry, 1)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _channel_input(usage="door_opener", duration=6.0)
    )
    assert result["step_id"] == "confirm_long_pulse"
    assert result["description_placeholders"]["duration"] == "6.0"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # 5 s exactly does not need a confirmation; neither does a long pulse channel
    for usage, duration in (("door_opener", 5.0), ("pulse", 60.0)):
        result = await _channel_form(hass, entry, 1)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], _channel_input(usage=usage, duration=duration)
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("overrides", "errors"),
    [
        ({"trigger_input": "3"}, {"trigger_input": "trigger_input_disabled"}),
        ({"coupling": "toggle"}, {"coupling": "coupling_only_switch"}),
        ({"usage": "switch", "trigger_input": "1"}, {"trigger_input": "trigger_only_pulse"}),
        (
            {"usage": "switch", "group": "2", "coupling": "linkage"},
            {"coupling": "group_requires_normal_mode"},
        ),
        (
            {"usage": "switch", "group": "1", "coupling": "edge"},
            {"coupling": "group_requires_normal_mode"},
        ),
    ],
)
async def test_options_channel_validation(
    hass: HomeAssistant, entry: MockConfigEntry, overrides: dict[str, Any], errors: dict[str, str]
) -> None:
    result = await _channel_form(hass, entry, 1)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _channel_input(**overrides)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "channel"
    assert result["errors"] == errors


async def test_options_trigger_with_enabled_input(hass: HomeAssistant, sim: SimulatedRelay) -> None:
    entry = await setup_entry(hass, sim, build_options(inputs={3: {"enabled": True}}))
    result = await _channel_form(hass, entry, 1)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        _channel_input(usage="door_opener", trigger_input="3", trigger_edge="falling"),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    channel = entry_from_options(entry.options).channels[0]
    assert channel.trigger_input == 3
    assert channel.trigger_edge == "falling"

    # the input can no longer be disabled
    result = await _options(hass, entry, "input_select")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"input": "3"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"enabled": False, "name": "E3", "device_type": "none", "inverted": False},
    )
    assert result["errors"] == {"enabled": "input_used_as_trigger"}


async def test_options_input(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _options(hass, entry, "input_select")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"input": "2"})
    assert result["step_id"] == "input"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"enabled": True, "name": "Fenster", "device_type": "window", "inverted": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    item = entry_from_options(entry.options).inputs[1]
    assert item.enabled
    assert item.inverted
    assert item.device_type == "window"
    assert hass.states.get("binary_sensor.relay_fenster").attributes["device_class"] == "window"


async def test_options_groups(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _options(hass, entry, "groups")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"pause_1": 0.0, "pause_2": 2.5, "pause_3": 10.0, "pause_4": 1.0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry_from_options(entry.options).group_pauses == (0.0, 2.5, 10.0, 1.0)

"""Options model: parsing, defaults and validation (SPEC 4.2)."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.waveshare_eth_relay.guard import ChannelUsage
from custom_components.waveshare_eth_relay.model import (
    ChannelConfig,
    ConfigValidationError,
    Edge,
    EntryConfig,
    InputConfig,
    channel_from_dict,
    entry_from_options,
    entry_to_options,
    validate_channel,
    validate_entry,
    validate_input_change,
)
from custom_components.waveshare_eth_relay.protocol import ControlMode


def test_defaults() -> None:
    config = entry_from_options({})
    assert config.scan_interval == 1.0
    assert [c.name for c in config.channels] == [f"Relais {i}" for i in range(1, 9)]
    assert [i.name for i in config.inputs] == [f"Eingang {i}" for i in range(1, 9)]
    assert all(c.usage is ChannelUsage.DISABLED for c in config.channels)
    assert all(not i.enabled for i in config.inputs)
    assert config.group_pauses == (1.0, 1.0, 1.0, 1.0)
    assert config.channels[0].duration == 1.0
    assert config.channels[0].group is None
    assert config.channels[0].trigger_input is None


def test_roundtrip() -> None:
    config = EntryConfig()
    channels = list(config.channels)
    channels[2] = ChannelConfig(
        index=2,
        name="Tor",
        usage=ChannelUsage.DOOR_OPENER,
        duration=2.5,
        group=3,
        trigger_input=4,
        trigger_edge=Edge.FALLING,
    )
    inputs = list(config.inputs)
    inputs[3] = InputConfig(index=3, name="Taster", enabled=True, inverted=True)
    config = dataclasses.replace(
        config, channels=tuple(channels), inputs=tuple(inputs), scan_interval=0.5
    )
    assert entry_from_options(entry_to_options(config)) == config


def test_clamping_of_stored_values() -> None:
    config = entry_from_options(
        {
            "scan_interval": 99,
            "channels": [{"usage": "pulse", "duration": 99999}, {"duration": 0}],
            "groups": [{"pause": -3}, {"pause": 42}],
        }
    )
    assert config.scan_interval == 10.0
    assert config.channels[0].duration == 3276.7
    assert config.channels[0].ticks == 32767
    assert config.channels[1].duration == 0.1
    assert config.group_pauses[:2] == (0.0, 10.0)


@pytest.mark.parametrize(
    ("seconds", "ticks", "effective"), [(0.1, 1, 0.1), (0.84, 8, 0.8), (2.0, 20, 2.0)]
)
def test_ticks(seconds: float, ticks: int, effective: float) -> None:
    channel = channel_from_dict(0, {"usage": "pulse", "duration": seconds})
    assert channel.ticks == ticks
    assert channel.pulse_seconds == effective
    assert channel.policy.pulse_ticks == ticks


def test_target_modes_and_policies() -> None:
    pulse = ChannelConfig(index=0, name="a", usage=ChannelUsage.PULSE)
    switch = ChannelConfig(index=1, name="b", usage=ChannelUsage.SWITCH, coupling=ControlMode.EDGE)
    off = ChannelConfig(index=2, name="c")
    assert pulse.target_mode is ControlMode.NORMAL
    assert switch.target_mode is ControlMode.EDGE
    assert off.target_mode is None
    assert not off.active
    assert switch.policy.pulse_ticks == 0
    assert pulse.number == 1


def _with_input(enabled: bool) -> EntryConfig:
    config = EntryConfig()
    inputs = list(config.inputs)
    inputs[0] = InputConfig(index=0, name="x", enabled=enabled)
    return dataclasses.replace(config, inputs=tuple(inputs))


@pytest.mark.parametrize(
    ("channel", "key"),
    [
        (ChannelConfig(0, "x", ChannelUsage.PULSE, group=5), "invalid_group"),
        (ChannelConfig(0, "x", ChannelUsage.PULSE, duration=0.0), "invalid_duration"),
        (ChannelConfig(0, "x", ChannelUsage.PULSE, duration=4000.0), "invalid_duration"),
        (
            ChannelConfig(0, "x", ChannelUsage.DOOR_OPENER, coupling=ControlMode.TOGGLE),
            "coupling_only_switch",
        ),
        (ChannelConfig(0, "x", ChannelUsage.PULSE, trigger_input=9), "invalid_input"),
        (ChannelConfig(0, "x", ChannelUsage.PULSE, trigger_input=2), "trigger_input_disabled"),
        (ChannelConfig(0, "x", ChannelUsage.SWITCH, trigger_input=1), "trigger_only_pulse"),
        (
            ChannelConfig(0, "x", ChannelUsage.SWITCH, group=1, coupling=ControlMode.LINKAGE),
            "group_requires_normal_mode",
        ),
    ],
)
def test_validate_channel_errors(channel: ChannelConfig, key: str) -> None:
    with pytest.raises(ConfigValidationError) as err:
        validate_channel(channel, _with_input(True))
    assert err.value.key == key


def test_validate_channel_ok() -> None:
    config = _with_input(True)
    for channel in (
        ChannelConfig(0, "x", ChannelUsage.PULSE, trigger_input=1, group=4),
        ChannelConfig(0, "x", ChannelUsage.SWITCH, group=2),
        ChannelConfig(0, "x", ChannelUsage.SWITCH, coupling=ControlMode.LINKAGE),
        ChannelConfig(0, "x", ChannelUsage.DISABLED, group=9, trigger_input=9),
    ):
        validate_channel(channel, config)


def test_validate_input_change() -> None:
    config = _with_input(True)
    channels = list(config.channels)
    channels[0] = ChannelConfig(0, "x", ChannelUsage.PULSE, trigger_input=1)
    config = dataclasses.replace(config, channels=tuple(channels))
    validate_entry(config)
    with pytest.raises(ConfigValidationError):
        validate_input_change(InputConfig(0, "x", enabled=False), config)
    validate_input_change(InputConfig(1, "y", enabled=False), config)
    validate_input_change(InputConfig(0, "x", enabled=True), config)


def test_group_members() -> None:
    config = EntryConfig()
    channels = list(config.channels)
    channels[0] = ChannelConfig(0, "a", ChannelUsage.PULSE, group=1)
    channels[1] = ChannelConfig(1, "b", ChannelUsage.SWITCH, group=1)
    channels[2] = ChannelConfig(2, "c", ChannelUsage.DISABLED, group=1)
    config = dataclasses.replace(config, channels=tuple(channels))
    assert [c.index for c in config.group_members(1)] == [0, 1]
    assert config.group_members(2) == []
    assert config.group_pause(1) == 1.0

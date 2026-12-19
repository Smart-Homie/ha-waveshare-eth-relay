"""Tests for the write-command safety guard (SPEC section 3.2)."""

from __future__ import annotations

from itertools import product

import pytest

from custom_components.waveshare_eth_relay import protocol as p
from custom_components.waveshare_eth_relay.guard import (
    ChannelPolicy,
    ChannelUsage,
    Guard,
    SafetyViolation,
    duration_to_ticks,
)

PULSE_TICKS = 10  # configured pulse length for pulse/door opener channels

USAGES = list(ChannelUsage)
FUNCTIONS = [0x01, 0x02, 0x03, 0x05, 0x06, 0x0F, 0x10, 0x00, 0x41]
ADDRESSES = [
    *range(0x0000, 0x0008),  # relays
    0x0008,  # just past the relays
    0x00FF,  # all relays
    0x0100,
    0x0101,
    0x0107,
    0x01FF,  # toggle
    0x01FE,
    *range(0x0200, 0x0208),  # flash on
    0x0208,
    0x0400,
    0x0401,
    0x0407,  # flash off
    0x0500,
    *range(0x1000, 0x1008),  # control modes
    0x1008,
    0x2000,
    0x4000,
    0x8000,
    0xFFFF,
]
VALUES = [0x0000, 0x0001, 0x0002, 0x0003, 0x0004, 0x0009, 0x000A, 0x000B, 0x7FFF, 0x8000]
VALUES += [0xFF00, 0x5500, 0xFFFF]


def _policy(usage: ChannelUsage) -> ChannelPolicy:
    return ChannelPolicy(usage, PULSE_TICKS if usage.is_pulse else 0)


def _guard_all(usage: ChannelUsage) -> Guard:
    return Guard([_policy(usage)] * p.NUM_CHANNELS)


def _expected_allowed(usage: ChannelUsage, function: int, address: int, value: int) -> bool:
    """Independent restatement of the allow-list in SPEC 3.2 (plus DECISIONS D-001)."""
    if function == 0x05 and 0x0000 <= address <= 0x0007:
        if value == 0x0000:
            return True
        return value == 0xFF00 and usage is ChannelUsage.SWITCH
    if function == 0x05 and 0x0200 <= address <= 0x0207:
        return usage.is_pulse and 1 <= value <= PULSE_TICKS
    if function == 0x06 and 0x1000 <= address <= 0x1007:
        if usage.is_pulse:
            return value == 0
        if usage is ChannelUsage.SWITCH:
            return value in (0, 1, 2, 3)
    return False


CASES = list(product(USAGES, FUNCTIONS, ADDRESSES))


@pytest.mark.parametrize(("usage", "function", "address"), CASES)
def test_guard_matrix(usage: ChannelUsage, function: int, address: int) -> None:
    """Every (usage, FC, address) combination, checked against all test values."""
    guard = _guard_all(usage)
    wrong: list[str] = []
    for value in VALUES:
        expected = _expected_allowed(usage, function, address, value)
        try:
            guard.check_write(function, address, value)
            allowed = True
        except SafetyViolation:
            allowed = False
        if allowed != expected:
            wrong.append(f"value=0x{value:04X} allowed={allowed} expected={expected}")
    assert not wrong, wrong


def test_matrix_contains_allowed_and_forbidden_cases() -> None:
    results = [_expected_allowed(*case, value) for case in CASES for value in VALUES]
    assert 0 < sum(results) < len(results)


@pytest.mark.parametrize(
    ("function", "address", "value"),
    [
        (0x05, 0x00FF, 0xFF00),  # all on
        (0x05, 0x00FF, 0x0000),  # all off is also never used
        (0x05, 0x0000, 0x5500),  # toggle
        (0x05, 0x0100, 0xFF00),  # toggle relay 1
        (0x05, 0x01FF, 0xFF00),  # toggle all
        (0x05, 0x0400, 0x000A),  # flash off
        (0x0F, 0x0000, 0x0008),  # write multiple coils
        (0x10, 0x1000, 0x0008),  # write multiple registers
    ],
)
@pytest.mark.parametrize("usage", USAGES)
def test_always_forbidden(usage: ChannelUsage, function: int, address: int, value: int) -> None:
    with pytest.raises(SafetyViolation):
        _guard_all(usage).check_write(function, address, value)


@pytest.mark.parametrize("usage", [ChannelUsage.PULSE, ChannelUsage.DOOR_OPENER])
def test_pulse_channels_never_get_on(usage: ChannelUsage) -> None:
    guard = _guard_all(usage)
    for ch in range(p.NUM_CHANNELS):
        with pytest.raises(SafetyViolation):
            guard.check_write(0x05, ch, 0xFF00)
        for mode in (1, 2, 3):
            with pytest.raises(SafetyViolation):
                guard.check_write(0x06, 0x1000 + ch, mode)
        guard.check_write(0x05, 0x0200 + ch, PULSE_TICKS)
        guard.check_write(0x05, ch, 0x0000)
        guard.check_write(0x06, 0x1000 + ch, 0)


def test_disabled_channel_only_off() -> None:
    guard = _guard_all(ChannelUsage.DISABLED)
    guard.check_write(0x05, 0x0003, 0x0000)
    for function, address, value in [
        (0x05, 0x0003, 0xFF00),
        (0x05, 0x0203, 0x0001),
        (0x06, 0x1003, 0x0000),
    ]:
        with pytest.raises(SafetyViolation):
            guard.check_write(function, address, value)


def test_mixed_configuration_is_per_channel() -> None:
    policies = [
        ChannelPolicy(ChannelUsage.DOOR_OPENER, 10),
        ChannelPolicy(ChannelUsage.SWITCH),
        *[ChannelPolicy()] * 6,
    ]
    guard = Guard(policies)
    guard.check_write(0x05, 0x0001, 0xFF00)  # switch on ch2
    with pytest.raises(SafetyViolation):
        guard.check_write(0x05, 0x0000, 0xFF00)  # never on for the door opener
    guard.check_write(0x05, 0x0200, 10)
    with pytest.raises(SafetyViolation):
        guard.check_write(0x05, 0x0201, 10)  # no flash on a switch channel
    with pytest.raises(SafetyViolation):
        guard.check_write(0x05, 0x0200, 11)  # longer than configured
    assert guard.policies == tuple(policies)


def test_check_request_passes_reads_and_filters_writes() -> None:
    guard = _guard_all(ChannelUsage.PULSE)
    guard.check_request(p.read_coils())
    guard.check_request(p.read_inputs())
    guard.check_request(p.read_registers(p.ADDR_CONTROL_MODE_BASE, 8))
    guard.check_request(p.write_coil(0x0200, 1))
    with pytest.raises(SafetyViolation):
        guard.check_request(p.write_coil(0x0000, 0xFF00))
    with pytest.raises(SafetyViolation):
        guard.check_request(p.write_coil(0x0000, 0x5500))


def test_guard_requires_eight_channels() -> None:
    with pytest.raises(ValueError):
        Guard([ChannelPolicy()] * 7)


@pytest.mark.parametrize(
    ("usage", "ticks"),
    [
        (ChannelUsage.PULSE, 0),
        (ChannelUsage.PULSE, 0x8000),
        (ChannelUsage.DOOR_OPENER, 0),
        (ChannelUsage.SWITCH, 5),
        (ChannelUsage.DISABLED, 1),
    ],
)
def test_channel_policy_validation(usage: ChannelUsage, ticks: int) -> None:
    with pytest.raises(ValueError):
        ChannelPolicy(usage, ticks)


def test_is_pulse() -> None:
    assert ChannelUsage.PULSE.is_pulse
    assert ChannelUsage.DOOR_OPENER.is_pulse
    assert not ChannelUsage.SWITCH.is_pulse
    assert not ChannelUsage.DISABLED.is_pulse


@pytest.mark.parametrize(
    ("seconds", "ticks"),
    [
        (0.0, 1),
        (0.04, 1),
        (0.1, 1),
        (0.7, 7),
        (1.0, 10),
        (2.0, 20),
        (2.05, 20),
        (2.06, 21),
        (3276.7, 32767),
        (3276.8, 32767),
        (10000.0, 32767),
        (-5.0, 1),
    ],
)
def test_duration_to_ticks(seconds: float, ticks: int) -> None:
    assert duration_to_ticks(seconds) == ticks

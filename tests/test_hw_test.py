"""The hardware test script stays inside the approved limits."""

from __future__ import annotations

import pytest

from custom_components.waveshare_eth_relay.guard import ChannelUsage, SafetyViolation
from custom_components.waveshare_eth_relay.protocol import FunctionCode
from scripts import hw_test

from .simulator import SimulatedRelay

FC05 = FunctionCode.WRITE_SINGLE_COIL
FC06 = FunctionCode.WRITE_SINGLE_REGISTER


@pytest.mark.parametrize("channel", range(2, 8))
@pytest.mark.parametrize(
    ("function", "base", "value"),
    [(FC05, 0x0000, 0x0000), (FC05, 0x0000, 0xFF00), (FC05, 0x0200, 1), (FC06, 0x1000, 0)],
)
def test_channels_3_to_8_are_never_written(
    channel: int, function: int, base: int, value: int
) -> None:
    guard = hw_test.make_guard(ChannelUsage.SWITCH, ChannelUsage.SWITCH)
    with pytest.raises(SafetyViolation):
        guard.check_write(function, base + channel, value)


@pytest.mark.parametrize("address", [0x00FF, 0x0100, 0x0101, 0x01FF, 0x0400, 0x4000, 0x8000])
def test_other_addresses_are_rejected(address: int) -> None:
    guard = hw_test.make_guard(ChannelUsage.PULSE, ChannelUsage.SWITCH)
    for function in (FC05, FC06):
        with pytest.raises(SafetyViolation):
            guard.check_write(function, address, 0)


def test_pulse_limit_two_seconds() -> None:
    guard = hw_test.make_guard(ChannelUsage.PULSE, ChannelUsage.PULSE)
    guard.check_write(FC05, 0x0200, 20)
    guard.check_write(FC05, 0x0201, 1)
    with pytest.raises(SafetyViolation):
        guard.check_write(FC05, 0x0200, 21)


def test_normal_guard_still_applies() -> None:
    guard = hw_test.make_guard(ChannelUsage.PULSE, ChannelUsage.DISABLED)
    guard.check_write(FC05, 0x0000, 0x0000)
    with pytest.raises(SafetyViolation):
        guard.check_write(FC05, 0x0000, 0xFF00)  # pulse channel: never "on"
    with pytest.raises(SafetyViolation):
        guard.check_write(FC05, 0x0201, 5)  # disabled channel
    with pytest.raises(SafetyViolation):
        guard.check_write(FC06, 0x1000, 1)  # pulse channel: mode normal only


async def test_full_run_against_simulator(sim: SimulatedRelay) -> None:
    report = await hw_test.run(sim.host, sim.port, list(hw_test.TESTS))
    for name, result in report.items():
        assert "error" not in result, (name, result)
        assert result["state_after"]["modes"][:2] == [0, 0]
        assert result["state_after"]["coils"][:2] == [False, False]
    assert report["echo"]["all_exact"]
    assert len(report["echo"]["writes"]) >= 7
    assert report["off-during-pulse"]["off_immediately"]
    assert not report["off-during-pulse"]["came_back_on"]
    assert report["linkage"]["coil_after_on_command"] is False
    assert {w.address & 0xFF for w in sim.writes} <= {0, 1}
    assert all(w.value <= 20 for w in sim.writes if 0x0200 <= w.address < 0x0300)


async def test_poe_prepare_and_check_against_simulator(sim: SimulatedRelay) -> None:
    report = await hw_test.run(sim.host, sim.port, ["poe-prepare"])
    assert sim.coils[1]
    assert sim.modes[1] == 2
    report = await hw_test.run(sim.host, sim.port, ["poe-check"])
    assert report["poe-check"]["channel2_on_after_restart"] is True
    assert report["poe-check"]["restore"]["safe"]
    assert sim.modes[1] == 0
    assert not sim.coils[1]

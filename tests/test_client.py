"""Tests for the asyncio TCP client against the simulated module."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import logging
from typing import Any

import pytest

from custom_components.waveshare_eth_relay import client as client_mod
from custom_components.waveshare_eth_relay.client import (
    RelayClient,
    RelayCommunicationError,
    RelayConnectionError,
    RelayResponseError,
)
from custom_components.waveshare_eth_relay.guard import ChannelUsage, SafetyViolation
from custom_components.waveshare_eth_relay.protocol import ControlMode

from .conftest import make_guard
from .simulator import SimulatedRelay

U = ChannelUsage


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
async def client(sim: SimulatedRelay, clock: FakeClock) -> AsyncIterator[RelayClient]:
    guard = make_guard(U.DOOR_OPENER, U.SWITCH, U.PULSE, U.DISABLED, ticks=20)
    relay = RelayClient(sim.host, sim.port, guard, timeout=0.3, clock=clock)
    try:
        yield relay
    finally:
        await relay.close()


# --- reads -----------------------------------------------------------------


async def test_reads(client: RelayClient, sim: SimulatedRelay) -> None:
    sim.coils[1] = True
    sim.inputs[7] = True
    sim.modes[1] = 3
    assert await client.read_coils() == [False, True] + [False] * 6
    assert await client.read_inputs() == [False] * 7 + [True]
    assert await client.read_control_modes() == [0, 3, 0, 0, 0, 0, 0, 0]
    assert await client.read_firmware() == 100
    assert await client.read_device_address() == 1
    assert client.host == sim.host
    assert client.port == sim.port
    assert client.guard.policies[0].usage is U.DOOR_OPENER


async def test_single_persistent_connection(client: RelayClient, sim: SimulatedRelay) -> None:
    for _ in range(20):
        await client.read_coils()
        await client.read_inputs()
    assert sim.connections == 1
    assert client.connected


async def test_requests_are_serialised(client: RelayClient, sim: SimulatedRelay) -> None:
    sim.add_fault("delay", 0.05)
    await asyncio.gather(*(client.read_coils() for _ in range(10)))
    assert len(sim.log) == 10
    for previous, current in zip(sim.log, sim.log[1:], strict=False):
        assert previous.tx_time is not None
        assert current.rx_time >= previous.tx_time


# --- writes ------------------------------------------------------------------


async def test_pulse(client: RelayClient, sim: SimulatedRelay) -> None:
    await client.pulse(0, 7)
    assert sim.writes[-1].raw.hex() == "0105020000078db0"
    assert sim.coils[0]
    assert sim.flash_running(0)


async def test_switch_and_force_off(client: RelayClient, sim: SimulatedRelay) -> None:
    await client.set_switch(1, True)
    assert sim.coils[1]
    await client.set_switch(1, False)
    assert not sim.coils[1]
    sim.coils[3] = True
    await client.force_off(3)  # disabled channel: off is allowed
    assert not sim.coils[3]


async def test_control_mode(client: RelayClient, sim: SimulatedRelay) -> None:
    await client.set_control_mode(1, ControlMode.EDGE)
    assert sim.modes[1] == 3
    sim.modes[0] = 2
    await client.set_control_mode(0, ControlMode.NORMAL)
    assert sim.modes[0] == 0


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("pulse", (1, 5)),  # switch channel: no flash
        ("pulse", (3, 5)),  # disabled channel
        ("pulse", (0, 21)),  # longer than configured (D-001)
        ("pulse", (0, 0)),
        ("set_switch", (0, True)),  # door opener: never on
        ("set_switch", (2, True)),  # pulse: never on
        ("set_switch", (3, True)),  # disabled
        ("set_control_mode", (0, ControlMode.LINKAGE)),
        ("set_control_mode", (2, ControlMode.TOGGLE)),
        ("set_control_mode", (3, ControlMode.NORMAL)),  # disabled: no mode writes
    ],
)
async def test_guard_blocks_before_sending(
    client: RelayClient,
    sim: SimulatedRelay,
    method: str,
    args: tuple[Any, ...],
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR), pytest.raises(SafetyViolation):
        await getattr(client, method)(*args)
    assert sim.log == []
    assert not client.connected
    assert "Blocked unsafe command" in caplog.text


@pytest.mark.parametrize("channel", [-1, 8])
async def test_channel_out_of_range(client: RelayClient, sim: SimulatedRelay, channel: int) -> None:
    with pytest.raises(ValueError):
        await client.force_off(channel)
    with pytest.raises(ValueError):
        await client.pulse(channel, 1)
    with pytest.raises(ValueError):
        await client.set_switch(channel, False)
    with pytest.raises(ValueError):
        await client.set_control_mode(channel, ControlMode.NORMAL)
    assert sim.log == []


def test_no_generic_write_api() -> None:
    public = {name for name in dir(RelayClient) if not name.startswith("_")}
    assert public == {
        "close",
        "connected",
        "consecutive_failures",
        "unexpected_data_count",
        "force_off",
        "guard",
        "host",
        "port",
        "pulse",
        "read_coils",
        "read_control_modes",
        "read_device_address",
        "read_firmware",
        "read_inputs",
        "set_control_mode",
        "set_switch",
    }


# --- response handling -------------------------------------------------------


async def test_split_response_is_reassembled(client: RelayClient, sim: SimulatedRelay) -> None:
    sim.coils[0] = True
    sim.add_fault("split", 0.01)
    assert (await client.read_coils())[0]


async def test_exception_response_keeps_connection(
    client: RelayClient, sim: SimulatedRelay
) -> None:
    await client.read_coils()
    sim.add_fault("exception", 4)
    with pytest.raises(RelayCommunicationError, match="exception 0x04"):
        await client.read_coils()
    assert client.connected
    assert await client.read_coils() == [False] * 8
    assert sim.connections == 1


@pytest.mark.parametrize(
    ("kind", "arg"),
    [
        ("bad_crc", None),
        ("drop", None),
        ("delay", 0.5),
        ("disconnect", None),
        ("garbage", b"\x02\x01\x01\x00\x00\x00"),
        ("wrong_echo", None),
    ],
)
async def test_failures_raise_and_reconnect(
    client: RelayClient, sim: SimulatedRelay, clock: FakeClock, kind: str, arg: Any
) -> None:
    await client.read_coils()
    if kind == "wrong_echo":
        sim.add_fault(kind, arg, function=0x05)
        with pytest.raises(RelayCommunicationError, match="EchoMismatch"):
            await client.pulse(0, 5)
    else:
        sim.add_fault(kind, arg)
        with pytest.raises(RelayCommunicationError):
            await client.read_coils()
    assert not client.connected
    assert client.consecutive_failures == 1
    # Within the backoff window no reconnect is attempted.
    with pytest.raises(RelayCommunicationError, match="reconnect"):
        await client.read_coils()
    clock.now += 1.0
    sim.coils[4] = True
    assert (await client.read_coils())[4]
    assert client.consecutive_failures == 0
    assert sim.connections == 2


async def test_reconnect_after_connection_drop(
    client: RelayClient, sim: SimulatedRelay, clock: FakeClock
) -> None:
    await client.read_coils()
    await sim.drop_connections()
    await asyncio.sleep(0.05)
    with pytest.raises(RelayCommunicationError):
        await client.read_coils()
    clock.now += 1.0
    assert await client.read_inputs() == [False] * 8
    assert sim.connections == 2


async def test_backoff_sequence(sim: SimulatedRelay, clock: FakeClock) -> None:
    host, port = sim.host, sim.port
    await sim.stop()
    relay = RelayClient(host, port, make_guard(), timeout=0.3, clock=clock)
    for attempts, expected_delay in enumerate((1.0, 2.0, 5.0, 10.0, 30.0, 30.0), start=1):
        with pytest.raises(RelayCommunicationError, match="cannot connect"):
            await relay.read_coils()
        assert relay.consecutive_failures == attempts
        clock.now += expected_delay - 0.01
        with pytest.raises(RelayCommunicationError, match="reconnect"):
            await relay.read_coils()
        clock.now += 0.01
    await relay.close()


async def test_connect_timeout(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock, socket_enabled: None
) -> None:
    async def hang(*_args: Any, **_kwargs: Any) -> Any:
        await asyncio.sleep(10)

    monkeypatch.setattr(client_mod.asyncio, "open_connection", hang)
    relay = RelayClient("192.0.2.1", 4196, make_guard(), timeout=0.05, clock=clock)
    with pytest.raises(RelayCommunicationError, match="cannot connect"):
        await relay.read_coils()
    await relay.close()


async def test_closed_client_raises(client: RelayClient, sim: SimulatedRelay) -> None:
    await client.read_coils()
    await client.close()
    assert not client.connected
    with pytest.raises(RelayCommunicationError, match="closed"):
        await client.read_coils()


async def test_unsolicited_data_is_detected(
    client: RelayClient, sim: SimulatedRelay, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    """A response forwarded from another client must not be taken as ours."""
    sim.add_fault("extra", bytes.fromhex("010101015190"))
    assert await client.read_coils() == [False] * 8
    await asyncio.sleep(0.05)
    with pytest.raises(RelayCommunicationError, match="another client"):
        await client.read_coils()
    assert client.unexpected_data_count == 1
    assert not client.connected
    assert "another client connected" in caplog.text
    assert len(sim.log) == 1  # the second request was never sent
    clock.now += 1.0
    assert await client.read_coils() == [False] * 8


async def test_peer_close_detected_before_request(client: RelayClient, sim: SimulatedRelay) -> None:
    await client.read_coils()
    await sim.drop_connections()
    await asyncio.sleep(0.05)
    with pytest.raises(RelayCommunicationError, match="closed by the module"):
        await client.read_coils()
    assert len(sim.log) == 1


async def test_connection_reset_detected_before_request(
    client: RelayClient, sim: SimulatedRelay, monkeypatch: pytest.MonkeyPatch
) -> None:
    await client.read_coils()
    reader = client._reader
    assert reader is not None

    async def reset(_n: int = -1) -> bytes:
        raise ConnectionResetError("reset by peer")

    monkeypatch.setattr(reader, "read", reset)
    with pytest.raises(RelayCommunicationError, match="connection lost"):
        await client.read_coils()
    assert not client.connected


async def test_error_classes(client: RelayClient, sim: SimulatedRelay, clock: FakeClock) -> None:
    sim.add_fault("bad_crc")
    with pytest.raises(RelayResponseError):
        await client.read_coils()
    clock.now += 1.0
    sim.add_fault("drop")
    with pytest.raises(RelayConnectionError):
        await client.read_coils()
    clock.now += 2.0
    sim.add_fault("exception", 2)
    with pytest.raises(RelayResponseError):
        await client.read_coils()

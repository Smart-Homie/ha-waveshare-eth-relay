"""Sanity checks of the simulated module itself (raw frames, no client)."""

from __future__ import annotations

import asyncio

from custom_components.waveshare_eth_relay import protocol as p

from .simulator import SimulatedRelay


async def _raw(sim: SimulatedRelay, frame: bytes, expect: int) -> bytes:
    reader, writer = await asyncio.open_connection(sim.host, sim.port)
    try:
        writer.write(frame)
        await writer.drain()
        return await asyncio.wait_for(reader.readexactly(expect), 1)
    finally:
        writer.close()
        await writer.wait_closed()


async def test_read_firmware(sim: SimulatedRelay) -> None:
    req = p.read_registers(p.ADDR_FIRMWARE)
    assert p.parse_response(req, await _raw(sim, req.encode(), 7)) == [100]


async def test_flash_on_turns_off_after_ticks(sim: SimulatedRelay) -> None:
    req = p.write_coil(0x0200, 2)
    assert await _raw(sim, req.encode(), 8) == req.encode()
    assert sim.coils[0]
    assert sim.flash_running(0)
    await asyncio.sleep(0.3)
    assert not sim.coils[0]
    assert not sim.flash_running(0)


async def test_flash_off_turns_on_after_ticks(sim: SimulatedRelay) -> None:
    sim.coils[1] = True
    await _raw(sim, p.write_coil(0x0401, 1).encode(), 8)
    assert not sim.coils[1]
    await asyncio.sleep(0.2)
    assert sim.coils[1]


async def test_restarting_flash_is_counted(sim: SimulatedRelay) -> None:
    await _raw(sim, p.write_coil(0x0200, 5).encode(), 8)
    await _raw(sim, p.write_coil(0x0200, 5).encode(), 8)
    assert sim.flash_restarts == 1


async def test_bulk_and_toggle_commands(sim: SimulatedRelay) -> None:
    await _raw(sim, p.write_coil(0x00FF, 0xFF00).encode(), 8)
    assert all(sim.coils)
    await _raw(sim, p.write_coil(0x0100, 0xFF00).encode(), 8)
    assert not sim.coils[0]
    await _raw(sim, p.write_coil(0x01FF, 0xFF00).encode(), 8)
    assert sim.coils[0]
    assert not any(sim.coils[1:])
    await _raw(sim, p.write_coil(0x0001, 0x5500).encode(), 8)
    assert sim.coils[1]
    await _raw(sim, p.write_coil(0x00FF, 0x5500).encode(), 8)
    assert not sim.coils[0]
    assert len(sim.writes) == 5


async def test_linkage_mode_ignores_commands_and_follows_input(sim: SimulatedRelay) -> None:
    sim.modes[2] = 1
    await _raw(sim, p.write_coil(0x0002, 0xFF00).encode(), 8)
    assert not sim.coils[2]
    sim.set_input(2, True)
    assert sim.coils[2]
    sim.set_input(2, False)
    assert not sim.coils[2]


def test_toggle_and_edge_modes() -> None:
    sim = SimulatedRelay()
    sim.modes[0] = 2
    sim.set_input(0, True)
    sim.set_input(0, False)
    assert sim.coils[0]
    sim.set_input(0, True)
    assert not sim.coils[0]
    sim.modes[1] = 3
    sim.set_input(1, True)
    assert sim.coils[1]
    sim.set_input(1, False)
    assert not sim.coils[1]


async def test_exceptions_for_unknown_requests(sim: SimulatedRelay) -> None:
    resp = await _raw(sim, p.read_registers(0x2000).encode(), 5)
    assert resp[1] == 0x83
    resp = await _raw(sim, p.write_register(0x1000, 9).encode(), 5)
    assert resp[1] == 0x86
    resp = await _raw(sim, p.write_coil(0x0300, 1).encode(), 5)
    assert resp[1] == 0x85
    resp = await _raw(sim, p.read_coils(0, 9).encode(), 5)
    assert resp[1] == 0x81
    multi = p.append_crc(bytes.fromhex("010f0000000801ff"))
    resp = await _raw(sim, multi, 5)
    assert resp[1] == 0x8F
    assert sim.log[-1].function == 0x0F

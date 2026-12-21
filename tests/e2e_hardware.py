"""End-to-end check: Home Assistant core against the real module (SPEC 10.8).

Not collected by default (file name) and skipped without RELAY_E2E_HOST:

    RELAY_E2E_HOST=<module> pytest tests/e2e_hardware.py -s

Writes to the module! Only channels 1 and 2, pulses of 0.5 s, two control mode
writes. Nothing may be wired to the module. Both channels end off/normal.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import os
import sys

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.waveshare_eth_relay.const import DOMAIN, EVENT_WATCHDOG
from custom_components.waveshare_eth_relay.protocol import COIL_ON, write_coil, write_register

from .conftest import build_options

HOST = os.environ.get("RELAY_E2E_HOST")
PORT = int(os.environ.get("RELAY_E2E_PORT", "4196"))
pytestmark = pytest.mark.skipif(not HOST, reason="RELAY_E2E_HOST not set")

# The test harness only allows 127.0.0.1, so a child process relays the bytes.
PROXY = """
import asyncio, sys
async def pipe(r, w):
    try:
        while data := await r.read(1024):
            w.write(data); await w.drain()
    finally:
        w.close()
async def handle(r, w):
    rr, rw = await asyncio.open_connection(sys.argv[1], int(sys.argv[2]))
    await asyncio.gather(pipe(r, rw), pipe(rr, w), return_exceptions=True)
async def main():
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    print(server.sockets[0].getsockname()[1], flush=True)
    await server.serve_forever()
asyncio.run(main())
"""


@pytest.fixture
async def proxy_port(socket_enabled: None) -> AsyncIterator[int]:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", PROXY, str(HOST), str(PORT), stdout=asyncio.subprocess.PIPE
    )
    assert process.stdout is not None
    try:
        yield int(await asyncio.wait_for(process.stdout.readline(), 10))
    finally:
        process.terminate()
        await process.wait()


async def _until(check: Callable[[], bool], seconds: float, what: str) -> float:
    loop = asyncio.get_running_loop()
    start = loop.time()
    while not check():
        assert loop.time() - start < seconds, f"timeout: {what}"
        await asyncio.sleep(0.02)
    return loop.time() - start


async def test_end_to_end(hass: HomeAssistant, proxy_port: int) -> None:
    channels = {
        1: {"usage": "door_opener", "duration": 0.5, "group": 1},
        2: {"usage": "pulse", "duration": 0.5, "group": 1},
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Relay",
        unique_id="e2e",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: proxy_port},
        options=build_options(channels=channels, groups=[{"pause": 0.5}] + [{"pause": 0.0}] * 3),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    client = entry.runtime_data.client
    coordinator = entry.runtime_data.coordinator

    try:
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        (lock,) = [e.entity_id for e in entities if e.domain == "lock"]
        button = "button.relay_relais_2"
        assert button in [e.entity_id for e in entities]
        assert hass.states.get(lock).state == "locked"
        print("setup ok, entities:", len(entities))

        # Door opener and grouped pulse requested together: never overlapping.
        samples: list[tuple[bool, bool]] = []

        async def sample() -> None:
            while True:
                coils = await client.read_coils()
                samples.append((coils[0], coils[1]))
                await asyncio.sleep(0.02)

        def call(domain: str, service: str, entity: str) -> Awaitable[object]:
            return hass.services.async_call(domain, service, {"entity_id": entity}, blocking=True)

        sampler = asyncio.create_task(sample())
        await asyncio.gather(call("lock", "open", lock), call("button", "press", button))
        await asyncio.sleep(1.2)
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)
        on1 = sum(a for a, _ in samples)
        on2 = sum(b for _, b in samples)
        print(f"{len(samples)} samples, channel 1 on in {on1}, channel 2 on in {on2}")
        assert on1
        assert on2
        assert (True, True) not in samples
        assert samples[-1] == (False, False)
        assert hass.states.get(lock).state == "locked"

        # Foreign switch-on, past the guard: the watchdog switches it off.
        await asyncio.sleep(2.0)  # leave the pulse window (F7)
        events = async_capture_events(hass, EVENT_WATCHDOG)
        await client._request(write_coil(1, COIL_ON))
        took = await _until(lambda: bool(events), 5, "watchdog event")
        assert not (await client.read_coils())[1]
        issues = ir.async_get(hass)
        assert issues.async_get_issue(DOMAIN, f"watchdog_{entry.entry_id}_2")
        print(f"watchdog switched off after {took:.2f} s")

        # Foreign control mode change: corrected by the next mode check.
        await client._request(write_register(0x1000, 2))
        await asyncio.sleep(1.2)
        coordinator.invalidate_modes()
        drift = f"mode_drift_{entry.entry_id}_1"
        await _until(lambda: issues.async_get_issue(DOMAIN, drift) is not None, 15, "drift")
        assert (await client.read_control_modes())[:2] == [0, 0]
        print("mode drift corrected")
    finally:
        await asyncio.sleep(1.2)
        for channel in (0, 1):
            await client.force_off(channel)
        print("final:", await client.read_coils(), await client.read_control_modes())
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

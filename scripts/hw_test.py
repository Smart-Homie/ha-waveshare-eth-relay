"""Write tests against a real Waveshare Modbus POE ETH Relay (C) (SPEC section 10).

Hard limits, enforced by a guard in front of the client (and covered by
tests/test_hw_test.py):

* only channels 1 and 2 (index 0 and 1) may be written,
* flash-on pulses are at most 2.0 s (20 ticks),
* control modes of channels 1 and 2 are set back to normal (0) after every
  test, and the relays switched off, even if the test fails.

Nothing must be wired to the module while these tests run.

Usage:
    python scripts/hw_test.py HOST [--port 4196] [--json out.json] [TEST ...]
    python scripts/hw_test.py HOST poe-prepare   # before a PoE restart
    python scripts/hw_test.py HOST poe-check     # after the PoE restart
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import json
import logging
from pathlib import Path
import statistics
import sys
import time
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.waveshare_eth_relay.client import RelayClient
from custom_components.waveshare_eth_relay.guard import (
    ChannelPolicy,
    ChannelUsage,
    Guard,
    SafetyViolation,
)
from custom_components.waveshare_eth_relay.protocol import (
    ADDR_CONTROL_MODE_BASE,
    ADDR_FLASH_ON_BASE,
    ADDR_RELAY_BASE,
    ControlMode,
    FunctionCode,
)

ALLOWED_CHANNELS: Final = (0, 1)
MAX_TICKS: Final = 20
NUM_CHANNELS: Final = 8

Report = dict[str, Any]


class LimitedGuard(Guard):
    """The normal guard plus the limits of the hardware test approval."""

    def check_write(self, function: int, address: int, value: int) -> None:
        """Reject writes outside channels 1-2 and pulses longer than 2 s."""
        channel = address & 0x00FF
        base = address & 0xFF00
        if base not in {ADDR_RELAY_BASE, ADDR_FLASH_ON_BASE, ADDR_CONTROL_MODE_BASE} or address > (
            base + NUM_CHANNELS - 1
        ):
            raise SafetyViolation(f"hw_test: address 0x{address:04X} not allowed")
        if channel not in ALLOWED_CHANNELS:
            raise SafetyViolation(f"hw_test: channel {channel + 1} not allowed")
        if base == ADDR_FLASH_ON_BASE and value > MAX_TICKS:
            raise SafetyViolation(f"hw_test: pulse of {value} ticks > {MAX_TICKS}")
        super().check_write(function, address, value)


def make_guard(usage0: ChannelUsage, usage1: ChannelUsage) -> LimitedGuard:
    """Guard with channel 1/2 usages; all other channels disabled."""

    def policy(usage: ChannelUsage) -> ChannelPolicy:
        return ChannelPolicy(usage, MAX_TICKS if usage.is_pulse else 0)

    policies = [policy(usage0), policy(usage1)] + [
        ChannelPolicy(ChannelUsage.DISABLED, 0) for _ in range(NUM_CHANNELS - 2)
    ]
    return LimitedGuard(policies)


class FrameRecorder(logging.Handler):
    """Collects the client's "TX ... RX ..." debug lines."""

    def __init__(self) -> None:
        """Start with an empty list."""
        super().__init__(logging.DEBUG)
        self.frames: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Store TX/RX pairs."""
        message = record.getMessage()
        if message.startswith("TX ") and " RX " in message:
            tx, rx = message[3:].split(" RX ", 1)
            self.frames.append((tx, rx))


class Session:
    """One client with test limits; restores the safe state on exit."""

    def __init__(self, host: str, port: int, usage0: ChannelUsage, usage1: ChannelUsage) -> None:
        """Create the client (not connected yet)."""
        self.client = RelayClient(host, port, make_guard(usage0, usage1))

    async def restore(self) -> Report:
        """Channels 1-2: relays off, control modes normal; verify."""
        for channel in ALLOWED_CHANNELS:
            await self.client.force_off(channel)
        modes = await self.client.read_control_modes()
        for channel in ALLOWED_CHANNELS:
            if modes[channel] != ControlMode.NORMAL:
                await self.client.set_control_mode(channel, ControlMode.NORMAL)
        coils = await self.client.read_coils()
        modes = await self.client.read_control_modes()
        ok = not any(coils[c] for c in ALLOWED_CHANNELS) and all(
            modes[c] == ControlMode.NORMAL for c in ALLOWED_CHANNELS
        )
        return {"coils": coils, "modes": modes, "safe": ok}

    async def close(self) -> None:
        """Close the connection."""
        await self.client.close()


async def _wait_until(
    read: Callable[[], Awaitable[list[bool]]], channel: int, value: bool, limit: float
) -> tuple[float | None, int]:
    """Poll until coil == value; return (monotonic time, number of reads)."""
    end = time.monotonic() + limit
    reads = 0
    while time.monotonic() < end:
        coils = await read()
        reads += 1
        if coils[channel] == value:
            return time.monotonic(), reads
    return None, reads


# --------------------------------------------------------------------- tests


async def test_off_during_pulse(host: str, port: int) -> Report:
    """SPEC 10.2: "off" while a 2 s pulse runs, then wait for the timer."""
    session = Session(host, port, ChannelUsage.PULSE, ChannelUsage.DISABLED)
    client = session.client
    try:
        await client.pulse(0, MAX_TICKS)
        await asyncio.sleep(0.5)
        on_before = (await client.read_coils())[0]
        await client.force_off(0)
        off_after = not (await client.read_coils())[0]
        samples = []
        end = time.monotonic() + 2.5
        while time.monotonic() < end:  # does the timer switch on again?
            samples.append((await client.read_coils())[0])
            await asyncio.sleep(0.05)
        # second part: a new pulse after "off" works normally
        await client.pulse(0, 5)
        t0 = time.monotonic()
        t_off, _ = await _wait_until(client.read_coils, 0, False, 2.0)
        return {
            "on_before_off": on_before,
            "off_immediately": off_after,
            "came_back_on": any(samples),
            "samples": len(samples),
            "new_pulse_after_off_s": None if t_off is None else round(t_off - t0, 3),
        }
    finally:
        await session.restore()
        await session.close()


async def test_pulse_duration(host: str, port: int) -> Report:
    """SPEC 10.5: measured on time vs. configured ticks."""
    session = Session(host, port, ChannelUsage.PULSE, ChannelUsage.DISABLED)
    client = session.client
    results: list[Report] = []
    try:
        for ticks in (1, 2, 5, 10, 20):
            measured = []
            for _ in range(3):
                t_cmd = time.monotonic()
                await client.pulse(0, ticks)
                t_echo = time.monotonic()
                t_off, reads = await _wait_until(client.read_coils, 0, False, ticks / 10 + 1)
                if t_off is None:
                    raise RuntimeError(f"channel 1 still on after {ticks} ticks + 1 s")
                measured.append(
                    {
                        "upper_s": round(t_off - t_cmd, 3),
                        "lower_s": round(t_off - t_echo - 0.010, 3),
                        "reads": reads,
                    }
                )
                await asyncio.sleep(0.3)
            uppers = [m["upper_s"] for m in measured]
            results.append(
                {
                    "ticks": ticks,
                    "configured_s": ticks / 10,
                    "measured_upper_s": uppers,
                    "median_upper_s": round(statistics.median(uppers), 3),
                    "deviation_s": round(statistics.median(uppers) - ticks / 10, 3),
                }
            )
        return {"channel": 1, "results": results}
    finally:
        await session.restore()
        await session.close()


async def test_retrigger(host: str, port: int) -> Report:
    """Does a second flash-on restart the timer of a running pulse?"""
    session = Session(host, port, ChannelUsage.PULSE, ChannelUsage.DISABLED)
    client = session.client
    try:
        t0 = time.monotonic()
        await client.pulse(0, 10)  # 1.0 s
        await asyncio.sleep(0.6)
        await client.pulse(0, 10)  # again 1.0 s, 0.6 s later
        t_off, _ = await _wait_until(client.read_coils, 0, False, 3.0)
        total = None if t_off is None else round(t_off - t0, 3)
        return {
            "total_on_s": total,
            "interpretation": (
                "timer restarted (≈1.6 s)"
                if total is not None and total > 1.4
                else "second pulse ignored or not extending (≈1.0 s)"
            ),
        }
    finally:
        await session.restore()
        await session.close()


async def test_echo(host: str, port: int) -> Report:
    """SPEC 10.7: FC05 (coil, flash-on) and FC06 answer with an exact echo."""
    recorder = FrameRecorder()
    logger = logging.getLogger("custom_components.waveshare_eth_relay.client")
    logger.addHandler(recorder)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    session = Session(host, port, ChannelUsage.PULSE, ChannelUsage.SWITCH)
    client = session.client
    try:
        await client.pulse(0, 3)  # FC05 0x0200
        await asyncio.sleep(0.5)
        await client.force_off(0)  # FC05 0x0000 0x0000
        await client.set_switch(1, True)  # FC05 0x0001 0xFF00
        await client.set_switch(1, False)  # FC05 0x0001 0x0000
        await client.set_control_mode(1, ControlMode.TOGGLE)  # FC06 0x1001 2
        await client.set_control_mode(1, ControlMode.NORMAL)  # FC06 0x1001 0
        await client.set_control_mode(0, ControlMode.NORMAL)  # FC06 0x1000 0
    finally:
        restore = await session.restore()
        await session.close()
        logger.removeHandler(recorder)
        logger.setLevel(old_level)
    writes = [
        {"tx": tx, "rx": rx, "exact_echo": tx == rx}
        for tx, rx in recorder.frames
        if tx[2:4]
        in {f"{FunctionCode.WRITE_SINGLE_COIL:02x}", f"{FunctionCode.WRITE_SINGLE_REGISTER:02x}"}
    ]
    return {
        "writes": writes,
        "all_exact": all(w["exact_echo"] for w in writes),
        "restored": restore["safe"],
    }


async def test_linkage_ignores_writes(host: str, port: int) -> Report:
    """In linkage mode (1), does the module ignore coil writes?"""
    session = Session(host, port, ChannelUsage.DISABLED, ChannelUsage.SWITCH)
    client = session.client
    try:
        await client.set_control_mode(1, ControlMode.LINKAGE)
        mode = (await client.read_control_modes())[1]
        await client.set_switch(1, True)
        await asyncio.sleep(0.2)
        coil = (await client.read_coils())[1]
        await client.force_off(1)
        return {"mode_read_back": mode, "coil_after_on_command": coil}
    finally:
        await session.restore()
        await session.close()


async def test_write_response_times(host: str, port: int) -> Report:
    """SPEC 10.6 for writes: FC05 "off" and FC06 "normal" on channel 1."""
    session = Session(host, port, ChannelUsage.PULSE, ChannelUsage.DISABLED)
    client = session.client
    result: Report = {}
    try:
        # FC06 is stored persistently by the module and can make it stop
        # answering when sent in quick succession (docs/hardware-notes.md):
        # only a few, spaced writes.
        for name, call, count, gap in (
            ("fc05_off", lambda: client.force_off(0), 50, 0.0),
            ("fc06_normal", lambda: client.set_control_mode(0, ControlMode.NORMAL), 10, 0.5),
        ):
            times = []
            for _ in range(count):
                start = time.perf_counter()
                await call()
                times.append((time.perf_counter() - start) * 1000)
                await asyncio.sleep(gap)
            times.sort()
            result[name] = {
                "min_ms": round(times[0], 1),
                "median_ms": round(statistics.median(times), 1),
                "p95_ms": round(times[int(len(times) * 0.95) - 1], 1),
                "max_ms": round(times[-1], 1),
            }
        return result
    finally:
        await session.restore()
        await session.close()


async def poe_prepare(host: str, port: int) -> Report:
    """Before a PoE restart: channel 2 on and in toggle mode (2)."""
    session = Session(host, port, ChannelUsage.DISABLED, ChannelUsage.SWITCH)
    client = session.client
    try:
        await client.set_control_mode(1, ControlMode.TOGGLE)
        await client.set_switch(1, True)
        return {
            "coils": await client.read_coils(),
            "modes": await client.read_control_modes(),
        }
    finally:
        await session.close()  # state is kept on purpose until poe-check


async def poe_check(host: str, port: int) -> Report:
    """After the PoE restart: read state, then restore the safe state."""
    session = Session(host, port, ChannelUsage.DISABLED, ChannelUsage.SWITCH)
    client = session.client
    try:
        coils = await client.read_coils()
        modes = await client.read_control_modes()
        return {
            "coils_after_restart": coils,
            "modes_after_restart": modes,
            "channel2_on_after_restart": coils[1],
            "channel2_mode_after_restart": modes[1],
            "restore": await session.restore(),
        }
    finally:
        await session.close()


TESTS: Final[dict[str, Callable[[str, int], Awaitable[Report]]]] = {
    "echo": test_echo,
    "off-during-pulse": test_off_during_pulse,
    "pulse-duration": test_pulse_duration,
    "retrigger": test_retrigger,
    "linkage": test_linkage_ignores_writes,
    "write-times": test_write_response_times,
}
SPECIAL: Final[dict[str, Callable[[str, int], Awaitable[Report]]]] = {
    "poe-prepare": poe_prepare,
    "poe-check": poe_check,
}


async def run(host: str, port: int, names: list[str]) -> Report:
    """Run the named tests one after another; check the safe state after each."""
    report: Report = {}
    for name in names:
        func = TESTS.get(name) or SPECIAL[name]
        try:
            report[name] = await func(host, port)
        except Exception as err:
            report[name] = {"error": repr(err)}
        if name != "poe-prepare":
            session = Session(host, port, ChannelUsage.DISABLED, ChannelUsage.DISABLED)
            try:
                coils = await session.client.read_coils()
                modes = await session.client.read_control_modes()
            finally:
                await session.close()
            report[name]["state_after"] = {"coils": coils, "modes": modes}
    return report


def main() -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("host")
    parser.add_argument("--port", type=int, default=4196)
    parser.add_argument("--json", type=Path)
    parser.add_argument("tests", nargs="*", help=f"tests: {', '.join([*TESTS, *SPECIAL])}")
    args = parser.parse_args()
    names = args.tests or list(TESTS)
    unknown = [n for n in names if n not in TESTS and n not in SPECIAL]
    if unknown:
        parser.error(f"unknown tests: {unknown}")
    report = asyncio.run(run(args.host, args.port, names))
    text = json.dumps(report, indent=2, default=str)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    with contextlib.suppress(KeyError, TypeError):
        if not all(
            not any(r["state_after"]["coils"][c] for c in ALLOWED_CHANNELS)
            for n, r in report.items()
            if n != "poe-prepare"
        ):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

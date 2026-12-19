"""Read-only probe of a real Waveshare Modbus POE ETH Relay (C).

Only FC01/02/03 requests are sent. The client is bound to a guard that
rejects *every* write, so even a programming error in this script cannot
switch a relay.

Usage:
    python scripts/probe_readonly.py HOST [--port 4196] [--samples 200]
        [--soak-seconds 600] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import statistics
import sys
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.waveshare_eth_relay.client import (
    RelayClient,
    RelayCommunicationError,
)
from custom_components.waveshare_eth_relay.guard import (
    ChannelPolicy,
    Guard,
    SafetyViolation,
)
from custom_components.waveshare_eth_relay.protocol import format_firmware


class ReadOnlyGuard(Guard):
    """Guard that rejects every write command."""

    def __init__(self) -> None:
        super().__init__([ChannelPolicy()] * 8)

    def check_write(self, function: int, address: int, value: int) -> None:
        raise SafetyViolation(f"read-only probe: write FC{function:02X} 0x{address:04X} blocked")


def make_client(host: str, port: int) -> RelayClient:
    return RelayClient(host, port, ReadOnlyGuard())


async def snapshot(client: RelayClient) -> dict[str, Any]:
    firmware = await client.read_firmware()
    return {
        "firmware_raw": firmware,
        "firmware": format_firmware(firmware),
        "device_address": await client.read_device_address(),
        "coils": await client.read_coils(),
        "inputs": await client.read_inputs(),
        "control_modes": await client.read_control_modes(),
    }


def _stats(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "min_ms": round(ordered[0] * 1000, 1),
        "median_ms": round(statistics.median(ordered) * 1000, 1),
        "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)] * 1000, 1),
        "max_ms": round(ordered[-1] * 1000, 1),
    }


async def response_times(client: RelayClient, samples: int) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, call in (
        ("read_coils", client.read_coils),
        ("read_inputs", client.read_inputs),
        ("read_control_modes", client.read_control_modes),
    ):
        times: list[float] = []
        errors = 0
        for _ in range(samples):
            start = time.perf_counter()
            try:
                await call()
            except RelayCommunicationError:
                errors += 1
                await asyncio.sleep(1.1)
                continue
            times.append(time.perf_counter() - start)
        result[name] = {**_stats(times), "errors": errors} if times else {"errors": errors}
    return result


async def poll_cycle_time(client: RelayClient, samples: int) -> dict[str, float]:
    """Time for one coordinator cycle (FC01 + FC02)."""
    times: list[float] = []
    for _ in range(samples):
        start = time.perf_counter()
        await client.read_coils()
        await client.read_inputs()
        times.append(time.perf_counter() - start)
    return _stats(times)


async def two_clients(host: str, port: int, rounds: int = 50) -> dict[str, Any]:
    """Two independent connections reading alternately and concurrently."""
    first, second = make_client(host, port), make_client(host, port)
    outcome: dict[str, Any] = {"first_errors": 0, "second_errors": 0}
    try:
        for _ in range(rounds):
            results = await asyncio.gather(
                first.read_coils(), second.read_inputs(), return_exceptions=True
            )
            outcome["first_errors"] += isinstance(results[0], Exception)
            outcome["second_errors"] += isinstance(results[1], Exception)
            if any(isinstance(r, Exception) for r in results):
                outcome.setdefault(
                    "example_error", repr(next(r for r in results if isinstance(r, Exception)))
                )
                await asyncio.sleep(1.1)
        outcome["rounds"] = rounds
        outcome["first_connected_at_end"] = first.connected
        outcome["second_connected_at_end"] = second.connected
    finally:
        await first.close()
        await second.close()
    return outcome


async def soak(client: RelayClient, seconds: float, interval: float = 1.0) -> dict[str, Any]:
    """Keep one connection open and poll at ``interval`` for ``seconds``."""
    reads = errors = 0
    reconnects = 0
    error_examples: list[str] = []
    end = time.monotonic() + seconds
    was_connected = client.connected
    while time.monotonic() < end:
        try:
            await client.read_coils()
            await client.read_inputs()
            reads += 1
            if not was_connected:
                reconnects += 1
        except RelayCommunicationError as err:
            errors += 1
            if len(error_examples) < 5:
                error_examples.append(str(err))
        was_connected = client.connected
        await asyncio.sleep(interval)
    return {
        "seconds": seconds,
        "interval_s": interval,
        "cycles_ok": reads,
        "errors": errors,
        "reconnects": reconnects,
        "error_examples": error_examples,
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    client = make_client(args.host, args.port)
    report: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        report["snapshot"] = await snapshot(client)
        report["response_times"] = await response_times(client, args.samples)
        report["poll_cycle"] = await poll_cycle_time(client, args.samples)
        report["two_clients"] = await two_clients(args.host, args.port)
        if args.soak_seconds > 0:
            report["soak"] = await soak(client, args.soak_seconds)
        report["snapshot_end"] = await snapshot(client)
    finally:
        await client.close()
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--port", type=int, default=4196)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--soak-seconds", type=float, default=600)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = asyncio.run(run(args))
    text = json.dumps(report, indent=2)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

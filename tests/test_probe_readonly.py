"""The hardware probe must never send a write frame."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from custom_components.waveshare_eth_relay.guard import SafetyViolation
from custom_components.waveshare_eth_relay.protocol import ControlMode

from .simulator import SimulatedRelay

SCRIPT = Path(__file__).parent.parent / "scripts" / "probe_readonly.py"


@pytest.fixture(scope="module")
def probe() -> ModuleType:
    spec = importlib.util.spec_from_file_location("probe_readonly", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_probe_sends_only_reads(probe: ModuleType, sim: SimulatedRelay) -> None:
    sim.coils[1] = True
    sim.modes[2] = 2
    args = argparse.Namespace(host=sim.host, port=sim.port, samples=5, soak_seconds=0.2)
    report = await probe.run(args)
    assert report["snapshot"]["firmware"] == "V1.00"
    assert report["snapshot"]["coils"][1] is True
    assert report["snapshot"]["control_modes"][2] == 2
    assert report["two_clients"]["first_errors"] == 0
    assert report["soak"]["errors"] == 0
    assert sim.log
    assert sim.writes == []
    assert {frame.function for frame in sim.log} <= {0x01, 0x02, 0x03}


async def test_read_only_guard_blocks_everything(probe: ModuleType, sim: SimulatedRelay) -> None:
    client = probe.make_client(sim.host, sim.port)
    try:
        for call in (
            client.force_off(0),
            client.set_switch(0, False),
            client.pulse(0, 1),
            client.set_control_mode(0, ControlMode.NORMAL),
        ):
            with pytest.raises(SafetyViolation):
                await call
    finally:
        await client.close()
    assert sim.log == []

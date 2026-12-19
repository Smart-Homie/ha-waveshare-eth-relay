"""Simulated Waveshare Modbus POE ETH Relay (C) for tests.

An asyncio TCP server that speaks Modbus RTU over TCP like the real module:
coils, discrete inputs, control modes (including linkage/toggle/edge
coupling to the input with the same index), firmware/address registers and
the flash-on/flash-off timers. Faults can be injected per request, and every
received frame is logged so tests can assert what was (not) sent.

Run standalone (e.g. for the ha-test smoke test):
    python -m tests.simulator --host 0.0.0.0 --port 14196
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
import contextlib
from dataclasses import dataclass, field
import logging
import time
from typing import Any

from custom_components.waveshare_eth_relay.protocol import append_crc, crc_valid

_LOGGER = logging.getLogger(__name__)

NUM = 8
FIRMWARE = 100  # V1.00


@dataclass
class Fault:
    """A fault applied to the next matching request."""

    # drop | bad_crc | split | exception | disconnect | delay | garbage | wrong_echo | extra
    kind: str
    arg: Any = None
    function: int | None = None  # only apply to this function code


@dataclass
class LoggedFrame:
    """One request frame received by the simulator."""

    raw: bytes
    function: int
    address: int
    value: int
    rx_time: float = 0.0
    tx_time: float | None = None

    @property
    def is_write(self) -> bool:
        return self.function in (0x05, 0x06, 0x0F, 0x10)


@dataclass
class SimulatedRelay:
    """State and server of the simulated module."""

    tick_seconds: float = 0.1
    coils: list[bool] = field(default_factory=lambda: [False] * NUM)
    inputs: list[bool] = field(default_factory=lambda: [False] * NUM)
    modes: list[int] = field(default_factory=lambda: [0] * NUM)
    firmware: int = FIRMWARE
    device_address: int = 1
    log: list[LoggedFrame] = field(default_factory=list)
    faults: deque[Fault] = field(default_factory=deque)
    connections: int = 0
    active_connections: int = 0
    flash_restarts: int = 0
    stuck: set[int] = field(default_factory=set)
    """Channels whose coil ignores write commands (echoed, not executed)."""
    mode_locked: set[int] = field(default_factory=set)
    """Channels whose control mode ignores FC06 writes."""
    _timers: dict[int, asyncio.TimerHandle] = field(default_factory=dict)
    _server: asyncio.Server | None = None
    _writers: set[asyncio.StreamWriter] = field(default_factory=set)
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)
    host: str = "127.0.0.1"
    port: int = 0

    # ----------------------------------------------------------- lifecycle

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._server = await asyncio.start_server(self._handle, host, port)
        sock = self._server.sockets[0]
        self.host, self.port = sock.getsockname()[:2]

    async def stop(self) -> None:
        for handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
        await self.drop_connections()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def drop_connections(self) -> None:
        """Close all client connections (simulates a network drop)."""
        for writer in list(self._writers):
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        self._writers.clear()

    # ------------------------------------------------------------- helpers

    @property
    def writes(self) -> list[LoggedFrame]:
        return [frame for frame in self.log if frame.is_write]

    def add_fault(self, kind: str, arg: Any = None, function: int | None = None) -> None:
        self.faults.append(Fault(kind, arg, function))

    def flash_running(self, channel: int) -> bool:
        return channel in self._timers

    def set_input(self, channel: int, value: bool) -> None:
        """Change a physical input and apply the module's coupling modes."""
        old = self.inputs[channel]
        self.inputs[channel] = value
        mode = self.modes[channel]
        if mode == 1:  # linkage: relay follows input
            self._set_coil(channel, value)
        elif (mode == 2 and value and not old) or (mode == 3 and value != old):
            # toggle: rising edge toggles; edge: every edge toggles
            self._set_coil(channel, not self.coils[channel])

    def external_switch_on(self, channel: int) -> None:
        """Simulate another client switching a relay on."""
        self._set_coil(channel, True)

    def _set_coil(self, channel: int, value: bool) -> None:
        self._cancel_timer(channel)
        self.coils[channel] = value

    def _cancel_timer(self, channel: int) -> None:
        handle = self._timers.pop(channel, None)
        if handle is not None:
            handle.cancel()

    def _start_flash(self, channel: int, ticks: int, on: bool) -> None:
        if channel in self._timers:
            self.flash_restarts += 1
        self._cancel_timer(channel)
        self.coils[channel] = on
        loop = asyncio.get_running_loop()

        def _done() -> None:
            self._timers.pop(channel, None)
            self.coils[channel] = not on

        self._timers[channel] = loop.call_later(ticks * self.tick_seconds, _done)

    # ------------------------------------------------------------ protocol

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self.active_connections += 1
        self._writers.add(writer)
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            while True:
                try:
                    frame = await reader.readexactly(8)
                except asyncio.IncompleteReadError, ConnectionError:
                    return
                if frame[1] in (0x0F, 0x10):
                    try:
                        frame += await reader.readexactly(frame[6] + 1)
                    except asyncio.IncompleteReadError, ConnectionError:
                        return
                if not await self._process(frame, writer):
                    return
        except ConnectionError:
            return
        finally:
            self.active_connections -= 1
            self._writers.discard(writer)
            self._tasks.discard(task)
            writer.close()

    async def _process(self, frame: bytes, writer: asyncio.StreamWriter) -> bool:
        function = frame[1]
        address = int.from_bytes(frame[2:4], "big")
        value = int.from_bytes(frame[4:6], "big")
        logged = LoggedFrame(frame, function, address, value, rx_time=time.monotonic())
        self.log.append(logged)

        fault = None
        if self.faults and self.faults[0].function in (None, function):
            fault = self.faults.popleft()

        if not crc_valid(frame) or frame[0] != self.device_address:
            return True  # a real RTU slave stays silent

        response = self._execute(function, address, value, frame)

        if fault is not None:
            match fault.kind:
                case "drop":
                    return True
                case "disconnect":
                    return False
                case "delay":
                    await asyncio.sleep(float(fault.arg))
                case "bad_crc":
                    response = response[:-1] + bytes([response[-1] ^ 0xFF])
                case "exception":
                    response = append_crc(bytes([1, function | 0x80, int(fault.arg)]))
                case "garbage":
                    response = bytes(fault.arg)
                case "wrong_echo":
                    body = bytearray(response[:-2])
                    body[-1] ^= 0x01
                    response = append_crc(bytes(body))
                case "split":
                    for byte in response:
                        writer.write(bytes([byte]))
                        await writer.drain()
                        await asyncio.sleep(float(fault.arg or 0.01))
                    logged.tx_time = time.monotonic()
                    return True
        writer.write(response)
        if fault is not None and fault.kind == "extra":
            # e.g. another client's response forwarded to this connection
            writer.write(bytes(fault.arg))
        await writer.drain()
        logged.tx_time = time.monotonic()
        return True

    def _execute(self, function: int, address: int, value: int, frame: bytes) -> bytes:
        def exc(code: int) -> bytes:
            return append_crc(bytes([1, function | 0x80, code]))

        if function in (0x01, 0x02):
            source = self.coils if function == 0x01 else self.inputs
            if address + value > NUM or value < 1:
                return exc(0x02)
            bits = 0
            for i in range(value):
                if source[address + i]:
                    bits |= 1 << i
            count = (value + 7) // 8
            return append_crc(bytes([1, function, count]) + bits.to_bytes(count, "little"))

        if function == 0x03:
            regs = self._read_registers(address, value)
            if regs is None:
                return exc(0x02)
            data = b"".join(r.to_bytes(2, "big") for r in regs)
            return append_crc(bytes([1, 0x03, len(data)]) + data)

        if function == 0x05:
            if not self._write_coil(address, value):
                return exc(0x02)
            return frame

        if function == 0x06:
            if 0x1000 <= address < 0x1000 + NUM and value <= 3:
                if address - 0x1000 not in self.mode_locked:
                    self.modes[address - 0x1000] = value
                return frame
            return exc(0x02)

        return exc(0x01)

    def _read_registers(self, address: int, count: int) -> list[int] | None:
        if address >= 0x1000 and address + count <= 0x1000 + NUM:
            return self.modes[address - 0x1000 : address - 0x1000 + count]
        if address == 0x4000 and count == 1:
            return [self.device_address]
        if address == 0x8000 and count == 1:
            return [self.firmware]
        return None

    def _write_coil(self, address: int, value: int) -> bool:
        if address < NUM:
            ch = address
            if self.modes[ch] == 1 or ch in self.stuck:
                return True  # linkage / stuck: command accepted but ignored
            if value == 0xFF00:
                self._set_coil(ch, True)
            elif value == 0x0000:
                self._set_coil(ch, False)
            elif value == 0x5500:
                self._set_coil(ch, not self.coils[ch])
            else:
                return False
            return True
        if address == 0x00FF:
            for ch in range(NUM):
                if value == 0x5500:
                    self._set_coil(ch, not self.coils[ch])
                else:
                    self._set_coil(ch, value == 0xFF00)
            return True
        if 0x0100 <= address < 0x0100 + NUM or address == 0x01FF:
            channels = range(NUM) if address == 0x01FF else [address - 0x0100]
            if value == 0xFF00:
                for ch in channels:
                    self._set_coil(ch, not self.coils[ch])
            return True
        if 0x0200 <= address < 0x0200 + NUM and 1 <= value <= 0x7FFF:
            self._start_flash(address - 0x0200, value, on=True)
            return True
        if 0x0400 <= address < 0x0400 + NUM and 1 <= value <= 0x7FFF:
            self._start_flash(address - 0x0400, value, on=False)
            return True
        return False


async def _main() -> None:  # pragma: no cover - manual tool
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=14196)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    sim = SimulatedRelay()
    await sim.start(args.host, args.port)
    _LOGGER.info("Simulated relay listening on %s:%s", sim.host, sim.port)
    try:
        await asyncio.Event().wait()
    finally:
        await sim.stop()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())

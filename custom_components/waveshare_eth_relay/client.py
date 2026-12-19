"""Asyncio TCP client for the Waveshare Modbus POE ETH Relay (C).

One persistent connection per config entry. All requests are serialised by
an :class:`asyncio.Lock` (one request in flight at a time, SPEC 2.1). Every
write passes the :class:`~.guard.Guard` *before* it is encoded and sent. The
public API only offers domain operations; there is no generic "write any
coil" method (SPEC 3.1).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import contextlib
import logging
import time
from typing import Final

from .guard import Guard, SafetyViolation
from .protocol import (
    ADDR_CONTROL_MODE_BASE,
    ADDR_DEVICE_ADDRESS,
    ADDR_FIRMWARE,
    ADDR_FLASH_ON_BASE,
    ADDR_RELAY_BASE,
    COIL_OFF,
    COIL_ON,
    HEADER_LENGTH,
    NUM_CHANNELS,
    ControlMode,
    ModbusExceptionResponse,
    ProtocolError,
    Request,
    parse_response,
    read_coils,
    read_inputs,
    read_registers,
    response_length,
    write_coil,
    write_register,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT: Final = 2.0
BACKOFF_STEPS: Final = (1.0, 2.0, 5.0, 10.0, 30.0)


class RelayCommunicationError(Exception):
    """Connection, timeout or protocol failure while talking to the module."""


class RelayConnectionError(RelayCommunicationError):
    """No connection, connection lost or no answer within the timeout."""


class RelayResponseError(RelayCommunicationError):
    """The module answered, but the answer is invalid or an exception."""


class RelayClient:
    """Persistent, serialised Modbus RTU-over-TCP client."""

    def __init__(
        self,
        host: str,
        port: int,
        guard: Guard,
        *,
        timeout: float = REQUEST_TIMEOUT,
        backoff: Sequence[float] = BACKOFF_STEPS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the client; the connection is opened on first use."""
        self._host = host
        self._port = port
        self._guard = guard
        self._timeout = timeout
        self._backoff = tuple(backoff)
        self._clock = clock
        self._lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._failures = 0
        self._next_attempt = 0.0
        self._closed = False
        self._unexpected_data = 0

    @property
    def host(self) -> str:
        """Return the configured host."""
        return self._host

    @property
    def port(self) -> int:
        """Return the configured port."""
        return self._port

    @property
    def guard(self) -> Guard:
        """Return the safety guard bound to this client."""
        return self._guard

    @property
    def connected(self) -> bool:
        """Return True while a TCP connection is open."""
        return self._writer is not None

    @property
    def unexpected_data_count(self) -> int:
        """Return how often unsolicited data was received (foreign client)."""
        return self._unexpected_data

    @property
    def consecutive_failures(self) -> int:
        """Return the number of consecutive connection failures."""
        return self._failures

    # ------------------------------------------------------------------ reads

    async def read_coils(self) -> list[bool]:
        """Read the 8 relay states (FC01)."""
        return _bits(await self._request(read_coils()))

    async def read_inputs(self) -> list[bool]:
        """Read the 8 digital inputs (FC02)."""
        return _bits(await self._request(read_inputs()))

    async def read_control_modes(self) -> list[int]:
        """Read the 8 control mode registers (FC03 0x1000)."""
        return _registers(await self._request(read_registers(ADDR_CONTROL_MODE_BASE, NUM_CHANNELS)))

    async def read_firmware(self) -> int:
        """Read the raw firmware register (FC03 0x8000)."""
        return _registers(await self._request(read_registers(ADDR_FIRMWARE)))[0]

    async def read_device_address(self) -> int:
        """Read the device address register (FC03 0x4000)."""
        return _registers(await self._request(read_registers(ADDR_DEVICE_ADDRESS)))[0]

    # ----------------------------------------------------------------- writes

    async def pulse(self, channel: int, ticks: int) -> None:
        """Flash-on: relay on for ``ticks`` x 100 ms, timed by the module."""
        await self._write(write_coil(ADDR_FLASH_ON_BASE + _channel(channel), ticks))

    async def set_switch(self, channel: int, on: bool) -> None:
        """Switch a relay on or off (switch channels only for on)."""
        value = COIL_ON if on else COIL_OFF
        await self._write(write_coil(ADDR_RELAY_BASE + _channel(channel), value))

    async def force_off(self, channel: int) -> None:
        """Switch a relay off (allowed for every channel)."""
        await self._write(write_coil(ADDR_RELAY_BASE + _channel(channel), COIL_OFF))

    async def set_control_mode(self, channel: int, mode: ControlMode) -> None:
        """Write the control mode register of a channel."""
        await self._write(write_register(ADDR_CONTROL_MODE_BASE + _channel(channel), int(mode)))

    # ------------------------------------------------------------- lifecycle

    async def close(self) -> None:
        """Close the connection; further requests raise."""
        self._closed = True
        async with self._lock:
            await self._disconnect()

    # --------------------------------------------------------------- internal

    async def _write(self, request: Request) -> None:
        try:
            self._guard.check_request(request)
        except SafetyViolation:
            # Programming error: log it, nothing has been sent.
            _LOGGER.exception("Blocked unsafe command to %s", self._host)
            raise
        await self._request(request)

    async def _request(self, request: Request) -> list[bool] | list[int] | None:
        async with self._lock:
            if self._closed:
                raise RelayConnectionError("client is closed")
            reader, writer = await self._ensure_connected()
            frame = request.encode()
            await self._check_idle_stream(reader)
            try:
                async with asyncio.timeout(self._timeout):
                    writer.write(frame)
                    await writer.drain()
                    header = await reader.readexactly(HEADER_LENGTH)
                    total = response_length(request, header)
                    rest = await reader.readexactly(total - HEADER_LENGTH)
                response = header + rest
                _LOGGER.debug("TX %s RX %s", frame.hex(), response.hex())
                return parse_response(request, response)
            except ModbusExceptionResponse as err:
                # A complete, well-formed frame: the stream is still in sync.
                raise RelayResponseError(str(err)) from err
            except TimeoutError as err:
                await self._fail()
                raise RelayConnectionError(
                    f"timeout after {self._timeout} s for {frame.hex()}"
                ) from err
            except (OSError, asyncio.IncompleteReadError) as err:
                await self._fail()
                raise RelayConnectionError(f"{type(err).__name__}: {err}") from err
            except ProtocolError as err:
                await self._fail()
                raise RelayResponseError(f"{type(err).__name__}: {err}") from err

    async def _check_idle_stream(self, reader: asyncio.StreamReader) -> None:
        """Fail if data or EOF is pending before a request is sent.

        RTU over TCP has no transaction id. The module forwards responses to
        every open connection (docs/hardware-notes.md), so pending bytes mean
        another client is talking to the module and the next response could
        not be attributed reliably (DECISIONS D-007).
        """
        try:
            async with asyncio.timeout(0):
                pending = await reader.read(256)
        except TimeoutError:
            return  # nothing pending: the stream is idle, as expected
        except OSError as err:
            await self._fail()
            raise RelayConnectionError(f"connection lost: {err!r}") from err
        await self._fail()
        if not pending:
            raise RelayConnectionError("connection closed by the module")
        self._unexpected_data += 1
        _LOGGER.warning(
            "Unexpected data %s from %s before request; is another client connected?",
            pending.hex(),
            self._host,
        )
        raise RelayResponseError(
            f"unexpected data {pending.hex()} from module (another client connected?)"
        )

    async def _ensure_connected(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._reader is not None and self._writer is not None:
            return self._reader, self._writer
        now = self._clock()
        if now < self._next_attempt:
            raise RelayConnectionError(
                f"reconnect to {self._host}:{self._port} in {self._next_attempt - now:.1f} s"
            )
        try:
            async with asyncio.timeout(self._timeout):
                reader, writer = await asyncio.open_connection(self._host, self._port)
        except (OSError, TimeoutError) as err:
            await self._fail()
            raise RelayConnectionError(
                f"cannot connect to {self._host}:{self._port}: {err!r}"
            ) from err
        _LOGGER.debug("Connected to %s:%s", self._host, self._port)
        self._reader, self._writer = reader, writer
        self._failures = 0
        self._next_attempt = 0.0
        return reader, writer

    async def _fail(self) -> None:
        """Drop the connection and schedule the next attempt with backoff."""
        await self._disconnect()
        delay = self._backoff[min(self._failures, len(self._backoff) - 1)]
        self._failures += 1
        self._next_attempt = self._clock() + delay

    async def _disconnect(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is None:
            return
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


def _channel(channel: int) -> int:
    if not 0 <= channel < NUM_CHANNELS:
        raise ValueError(f"channel out of range: {channel}")
    return channel


def _bits(payload: list[bool] | list[int] | None) -> list[bool]:
    assert payload is not None
    return [bool(bit) for bit in payload]


def _registers(payload: list[bool] | list[int] | None) -> list[int]:
    assert payload is not None
    return [int(value) for value in payload]

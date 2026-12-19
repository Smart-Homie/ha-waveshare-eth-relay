"""Modbus RTU frame handling for the Waveshare Modbus POE ETH Relay (C).

Pure module: no I/O, no Home Assistant imports. It builds request frames,
derives the expected response length from a partially received header and
validates responses as required by SPEC section 2.3.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Final

DEVICE_ADDRESS: Final = 0x01
NUM_CHANNELS: Final = 8

# Register map (SPEC section 2.2)
ADDR_RELAY_BASE: Final = 0x0000
ADDR_ALL_RELAYS: Final = 0x00FF
ADDR_TOGGLE_BASE: Final = 0x0100
ADDR_TOGGLE_ALL: Final = 0x01FF
ADDR_FLASH_ON_BASE: Final = 0x0200
ADDR_FLASH_OFF_BASE: Final = 0x0400
ADDR_INPUT_BASE: Final = 0x0000
ADDR_CONTROL_MODE_BASE: Final = 0x1000
ADDR_DEVICE_ADDRESS: Final = 0x4000
ADDR_FIRMWARE: Final = 0x8000

COIL_ON: Final = 0xFF00
COIL_OFF: Final = 0x0000
COIL_TOGGLE: Final = 0x5500

PULSE_TICKS_MIN: Final = 1
PULSE_TICKS_MAX: Final = 0x7FFF

# Minimum number of bytes needed before the total frame length is known:
# address, function code and (for reads) byte count / (for exceptions) code.
HEADER_LENGTH: Final = 3
EXCEPTION_FRAME_LENGTH: Final = 5
WRITE_FRAME_LENGTH: Final = 8
CRC_LENGTH: Final = 2

_MAX_READ_BITS: Final = 2000
_MAX_READ_REGISTERS: Final = 125


class FunctionCode(IntEnum):
    """Modbus function codes used by this integration."""

    READ_COILS = 0x01
    READ_DISCRETE_INPUTS = 0x02
    READ_HOLDING_REGISTERS = 0x03
    WRITE_SINGLE_COIL = 0x05
    WRITE_SINGLE_REGISTER = 0x06


READ_FUNCTIONS: Final = frozenset(
    {
        FunctionCode.READ_COILS,
        FunctionCode.READ_DISCRETE_INPUTS,
        FunctionCode.READ_HOLDING_REGISTERS,
    }
)
WRITE_FUNCTIONS: Final = frozenset(
    {FunctionCode.WRITE_SINGLE_COIL, FunctionCode.WRITE_SINGLE_REGISTER}
)


class ControlMode(IntEnum):
    """Relay control mode (register 0x1000 + channel)."""

    NORMAL = 0
    LINKAGE = 1
    TOGGLE = 2
    EDGE = 3


class ProtocolError(Exception):
    """Base class for invalid or unexpected responses."""


class CrcError(ProtocolError):
    """The response CRC does not match."""


class FrameError(ProtocolError):
    """The response frame is malformed or does not match the request."""


class EchoMismatch(ProtocolError):
    """A write response is not an exact echo of the request."""


class ModbusExceptionResponse(ProtocolError):
    """The device answered with a Modbus exception."""

    def __init__(self, function: int, code: int) -> None:
        """Store the function and exception code."""
        super().__init__(f"Modbus exception 0x{code:02X} for function 0x{function:02X}")
        self.function = function
        self.code = code


def crc16(data: bytes) -> int:
    """Return the Modbus CRC16 of ``data`` as an integer."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def append_crc(data: bytes) -> bytes:
    """Return ``data`` followed by its CRC16 (low byte first)."""
    return data + crc16(data).to_bytes(2, "little")


def crc_valid(frame: bytes) -> bool:
    """Return True if the trailing two bytes are the CRC of the rest."""
    if len(frame) < CRC_LENGTH + 1:
        return False
    return crc16(frame[:-CRC_LENGTH]) == int.from_bytes(frame[-CRC_LENGTH:], "little")


@dataclass(frozen=True, slots=True)
class Request:
    """A single Modbus request.

    For read functions ``value`` is the quantity to read, for write functions
    it is the value to write.
    """

    function: FunctionCode
    address: int
    value: int

    def __post_init__(self) -> None:
        """Validate field ranges."""
        if not 0 <= self.address <= 0xFFFF:
            raise ValueError(f"address out of range: {self.address}")
        if not 0 <= self.value <= 0xFFFF:
            raise ValueError(f"value out of range: {self.value}")
        is_bit_read = self.function in (
            FunctionCode.READ_COILS,
            FunctionCode.READ_DISCRETE_INPUTS,
        )
        if is_bit_read and not 1 <= self.value <= _MAX_READ_BITS:
            raise ValueError(f"bit count out of range: {self.value}")
        if (
            self.function == FunctionCode.READ_HOLDING_REGISTERS
            and not 1 <= self.value <= _MAX_READ_REGISTERS
        ):
            raise ValueError(f"register count out of range: {self.value}")

    @property
    def is_write(self) -> bool:
        """Return True for write requests."""
        return self.function in WRITE_FUNCTIONS

    @property
    def expected_byte_count(self) -> int:
        """Return the data byte count of a successful read response."""
        if self.function == FunctionCode.READ_HOLDING_REGISTERS:
            return self.value * 2
        if self.function in READ_FUNCTIONS:
            return (self.value + 7) // 8
        raise ValueError("byte count only defined for read requests")

    @property
    def expected_length(self) -> int:
        """Return the total length of a successful response frame."""
        if self.is_write:
            return WRITE_FRAME_LENGTH
        return HEADER_LENGTH + self.expected_byte_count + CRC_LENGTH

    def encode(self) -> bytes:
        """Return the complete RTU frame including CRC."""
        pdu = bytes((DEVICE_ADDRESS, int(self.function)))
        pdu += self.address.to_bytes(2, "big") + self.value.to_bytes(2, "big")
        return append_crc(pdu)


def read_coils(address: int = ADDR_RELAY_BASE, count: int = NUM_CHANNELS) -> Request:
    """Build a FC01 request."""
    return Request(FunctionCode.READ_COILS, address, count)


def read_inputs(address: int = ADDR_INPUT_BASE, count: int = NUM_CHANNELS) -> Request:
    """Build a FC02 request."""
    return Request(FunctionCode.READ_DISCRETE_INPUTS, address, count)


def read_registers(address: int, count: int = 1) -> Request:
    """Build a FC03 request."""
    return Request(FunctionCode.READ_HOLDING_REGISTERS, address, count)


def write_coil(address: int, value: int) -> Request:
    """Build a FC05 request (must pass the safety guard before sending)."""
    return Request(FunctionCode.WRITE_SINGLE_COIL, address, value)


def write_register(address: int, value: int) -> Request:
    """Build a FC06 request (must pass the safety guard before sending)."""
    return Request(FunctionCode.WRITE_SINGLE_REGISTER, address, value)


def response_length(request: Request, header: bytes) -> int:
    """Return the total response length derived from the first bytes.

    ``header`` must contain at least :data:`HEADER_LENGTH` bytes. Raises
    :class:`FrameError` if the header cannot belong to a valid response.
    """
    if len(header) < HEADER_LENGTH:
        raise ValueError("header too short")
    if header[0] != DEVICE_ADDRESS:
        raise FrameError(f"unexpected device address 0x{header[0]:02X}")
    function = header[1]
    if function == int(request.function) | 0x80:
        return EXCEPTION_FRAME_LENGTH
    if function != int(request.function):
        raise FrameError(f"unexpected function code 0x{function:02X}")
    if request.is_write:
        return WRITE_FRAME_LENGTH
    byte_count = header[2]
    if byte_count != request.expected_byte_count:
        raise FrameError(
            f"unexpected byte count {byte_count}, expected {request.expected_byte_count}"
        )
    return HEADER_LENGTH + byte_count + CRC_LENGTH


def _decode_bits(data: bytes, count: int) -> list[bool]:
    return [bool(data[i // 8] & (1 << (i % 8))) for i in range(count)]


def _decode_registers(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]


def parse_response(request: Request, frame: bytes) -> list[bool] | list[int] | None:
    """Validate ``frame`` against ``request`` and return the decoded payload.

    Returns a list of booleans for FC01/02, a list of register values for
    FC03 and ``None`` for writes. Raises a :class:`ProtocolError` subclass
    for every deviation listed in SPEC section 2.3.
    """
    if len(frame) < EXCEPTION_FRAME_LENGTH:
        raise FrameError(f"incomplete frame ({len(frame)} bytes)")
    if not crc_valid(frame):
        raise CrcError("CRC mismatch")
    if frame[0] != DEVICE_ADDRESS:
        raise FrameError(f"unexpected device address 0x{frame[0]:02X}")
    function = frame[1]
    if function == int(request.function) | 0x80:
        if len(frame) != EXCEPTION_FRAME_LENGTH:
            raise FrameError("malformed exception frame")
        raise ModbusExceptionResponse(int(request.function), frame[2])
    if function != int(request.function):
        raise FrameError(f"unexpected function code 0x{function:02X}")

    if request.is_write:
        if frame != request.encode():
            raise EchoMismatch(
                f"write response {frame.hex()} is not an echo of {request.encode().hex()}"
            )
        return None

    byte_count = frame[2]
    if byte_count != request.expected_byte_count:
        raise FrameError(
            f"unexpected byte count {byte_count}, expected {request.expected_byte_count}"
        )
    if len(frame) != request.expected_length:
        raise FrameError(f"frame length {len(frame)}, expected {request.expected_length}")
    data = frame[HEADER_LENGTH:-CRC_LENGTH]
    if request.function == FunctionCode.READ_HOLDING_REGISTERS:
        return _decode_registers(data)
    return _decode_bits(data, request.value)


def format_firmware(raw: int) -> str:
    """Format the firmware register value (e.g. 100 -> 'V1.00')."""
    return f"V{raw // 100}.{raw % 100:02d}"

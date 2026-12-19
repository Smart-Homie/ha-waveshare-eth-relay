"""Tests for the pure Modbus RTU protocol module."""

from __future__ import annotations

import pytest

from custom_components.waveshare_eth_relay import protocol as p


def _frame(hexstr: str) -> bytes:
    return p.append_crc(bytes.fromhex(hexstr))


# --- CRC -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "crc"),
    [
        ("010502000007", "8db0"),  # SPEC section 8 vector: flash-on ch1, 0.7 s
        ("01050000ff00", "8c3a"),  # relay 1 on
        ("010500000000", "cdca"),  # relay 1 off
        ("010100000008", "3dcc"),  # read 8 coils
        ("010200000008", "79cc"),  # read 8 inputs
        ("010380000001", "adca"),  # read firmware
    ],
)
def test_crc_known_vectors(payload: str, crc: str) -> None:
    data = bytes.fromhex(payload)
    assert p.crc16(data).to_bytes(2, "little").hex() == crc
    assert p.append_crc(data).hex() == payload + crc
    assert p.crc_valid(bytes.fromhex(payload + crc))


def test_crc_valid_rejects_short_and_wrong() -> None:
    assert not p.crc_valid(b"\x01\x02")
    assert not p.crc_valid(bytes.fromhex("0105020000078db1"))


# --- Request building -----------------------------------------------------


def test_request_builders_encode() -> None:
    assert p.read_coils().encode().hex() == "0101000000083dcc"
    assert p.read_inputs().encode().hex() == "01020000000879cc"
    assert p.read_registers(p.ADDR_FIRMWARE).encode().hex() == "010380000001adca"
    assert p.write_coil(0x0200, 7).encode().hex() == "0105020000078db0"
    assert p.write_register(0x1000, 0).encode()[:6].hex() == "010610000000"


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"function": p.FunctionCode.READ_COILS, "address": -1, "value": 1},
        {"function": p.FunctionCode.READ_COILS, "address": 0x10000, "value": 1},
        {"function": p.FunctionCode.WRITE_SINGLE_COIL, "address": 0, "value": -1},
        {"function": p.FunctionCode.WRITE_SINGLE_COIL, "address": 0, "value": 0x10000},
        {"function": p.FunctionCode.READ_COILS, "address": 0, "value": 0},
        {"function": p.FunctionCode.READ_DISCRETE_INPUTS, "address": 0, "value": 2001},
        {"function": p.FunctionCode.READ_HOLDING_REGISTERS, "address": 0, "value": 0},
        {"function": p.FunctionCode.READ_HOLDING_REGISTERS, "address": 0, "value": 126},
    ],
)
def test_request_rejects_out_of_range(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        p.Request(**kwargs)  # type: ignore[arg-type]


def test_expected_lengths() -> None:
    assert p.read_coils().expected_byte_count == 1
    assert p.read_coils(0, 9).expected_byte_count == 2
    assert p.read_registers(0x1000, 8).expected_byte_count == 16
    assert p.read_coils().expected_length == 6
    assert p.read_registers(0x1000, 8).expected_length == 21
    assert p.write_coil(0, 0).expected_length == 8
    with pytest.raises(ValueError):
        _ = p.write_coil(0, 0).expected_byte_count


# --- Response length from header -------------------------------------------


def test_response_length_read_write_exception() -> None:
    assert p.response_length(p.read_coils(), bytes.fromhex("010101")) == 6
    assert p.response_length(p.read_registers(0x1000, 8), bytes.fromhex("010310")) == 21
    assert p.response_length(p.write_coil(0, 0), bytes.fromhex("010500")) == 8
    assert p.response_length(p.read_coils(), bytes.fromhex("018102")) == 5


@pytest.mark.parametrize(
    ("request_", "header", "exc"),
    [
        (p.read_coils(), b"\x01\x01", ValueError),
        (p.read_coils(), bytes.fromhex("020101"), p.FrameError),
        (p.read_coils(), bytes.fromhex("010201"), p.FrameError),
        (p.read_coils(), bytes.fromhex("010102"), p.FrameError),
    ],
)
def test_response_length_errors(request_: p.Request, header: bytes, exc: type[Exception]) -> None:
    with pytest.raises(exc):
        p.response_length(request_, header)


# --- Response parsing -------------------------------------------------------


def test_parse_coils_and_inputs() -> None:
    assert p.parse_response(p.read_coils(), _frame("010101a5")) == [
        True,
        False,
        True,
        False,
        False,
        True,
        False,
        True,
    ]
    assert p.parse_response(p.read_inputs(), _frame("01020100")) == [False] * 8
    assert p.parse_response(p.read_coils(0, 9), _frame("0101020001")) == [False] * 8 + [True]


def test_parse_registers() -> None:
    frame = _frame("010310" + "0000000100020003" + "0000000000000000")
    assert p.parse_response(p.read_registers(0x1000, 8), frame) == [0, 1, 2, 3, 0, 0, 0, 0]
    assert p.parse_response(p.read_registers(p.ADDR_FIRMWARE), _frame("0103020064")) == [100]


def test_parse_write_echo() -> None:
    request = p.write_coil(0x0200, 7)
    assert p.parse_response(request, request.encode()) is None


def test_parse_write_echo_mismatch() -> None:
    request = p.write_coil(0x0200, 7)
    with pytest.raises(p.EchoMismatch):
        p.parse_response(request, _frame("010502000008"))
    with pytest.raises(p.EchoMismatch):
        p.parse_response(request, _frame("010502010007"))


def test_parse_bad_crc() -> None:
    frame = bytearray(_frame("010101a5"))
    frame[-1] ^= 0xFF
    with pytest.raises(p.CrcError):
        p.parse_response(p.read_coils(), bytes(frame))


@pytest.mark.parametrize("cut", [0, 1, 2, 3, 4])
def test_parse_incomplete_frame(cut: int) -> None:
    frame = _frame("010101a5")[:cut]
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(), frame)


def test_parse_truncated_read_with_valid_crc() -> None:
    # Byte count says 2, but only one data byte present (CRC recomputed).
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(0, 9), _frame("01010200"))


def test_parse_wrong_address() -> None:
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(), _frame("020101a5"))


def test_parse_wrong_function() -> None:
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(), _frame("010201a5"))


def test_parse_wrong_byte_count() -> None:
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(), _frame("01010200a5"))


def test_parse_exception_response() -> None:
    with pytest.raises(p.ModbusExceptionResponse) as err:
        p.parse_response(p.write_coil(0x0200, 7), _frame("018502"))
    assert err.value.code == 2
    assert err.value.function == 5
    assert "0x02" in str(err.value)


def test_parse_malformed_exception_response() -> None:
    with pytest.raises(p.FrameError):
        p.parse_response(p.read_coils(), _frame("01810200"))


def test_exception_hierarchy() -> None:
    for cls in (p.CrcError, p.FrameError, p.EchoMismatch, p.ModbusExceptionResponse):
        assert issubclass(cls, p.ProtocolError)


@pytest.mark.parametrize(("raw", "text"), [(100, "V1.00"), (101, "V1.01"), (230, "V2.30")])
def test_format_firmware(raw: int, text: str) -> None:
    assert p.format_firmware(raw) == text


def test_request_is_write() -> None:
    assert p.write_coil(0, 0).is_write
    assert p.write_register(0x1000, 0).is_write
    assert not p.read_coils().is_write

"""Safety filter for every write command (SPEC section 3.2).

The guard is an allow-list: a write is sent only if it matches one of the
explicitly permitted patterns for the channel's configured usage. Everything
else raises :class:`SafetyViolation` and is never sent. Pure module: no I/O,
no Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .protocol import (
    ADDR_CONTROL_MODE_BASE,
    ADDR_FLASH_ON_BASE,
    ADDR_RELAY_BASE,
    COIL_OFF,
    COIL_ON,
    NUM_CHANNELS,
    PULSE_TICKS_MAX,
    PULSE_TICKS_MIN,
    ControlMode,
    FunctionCode,
    Request,
)

DURATION_MIN_S: Final = 0.1
DURATION_MAX_S: Final = 3276.7

_CONTROL_MODE_VALUES: Final = frozenset(int(mode) for mode in ControlMode)


class ChannelUsage(StrEnum):
    """Configured usage of a relay channel."""

    DISABLED = "disabled"
    PULSE = "pulse"
    DOOR_OPENER = "door_opener"
    SWITCH = "switch"

    @property
    def is_pulse(self) -> bool:
        """Return True for usages that may only be driven by flash-on."""
        return self in (ChannelUsage.PULSE, ChannelUsage.DOOR_OPENER)


class SafetyViolation(Exception):
    """A write command was rejected by the guard (programming error)."""


@dataclass(frozen=True, slots=True)
class ChannelPolicy:
    """What the guard needs to know about one channel."""

    usage: ChannelUsage = ChannelUsage.DISABLED
    pulse_ticks: int = 0
    """Configured pulse length in 100 ms ticks (pulse/door opener only)."""

    def __post_init__(self) -> None:
        """Validate the policy."""
        if self.usage.is_pulse:
            if not PULSE_TICKS_MIN <= self.pulse_ticks <= PULSE_TICKS_MAX:
                raise ValueError(f"pulse ticks out of range: {self.pulse_ticks}")
        elif self.pulse_ticks != 0:
            raise ValueError("pulse ticks only allowed for pulse/door opener channels")


def duration_to_ticks(seconds: float) -> int:
    """Convert a pulse duration in seconds to 100 ms ticks (SPEC 4.2)."""
    ticks = round(seconds * 10)
    return max(PULSE_TICKS_MIN, min(PULSE_TICKS_MAX, ticks))


class Guard:
    """Allow-list filter for write commands, bound to one channel configuration."""

    def __init__(self, policies: Sequence[ChannelPolicy]) -> None:
        """Create a guard for exactly :data:`NUM_CHANNELS` channels."""
        if len(policies) != NUM_CHANNELS:
            raise ValueError(f"expected {NUM_CHANNELS} channel policies")
        self._policies: tuple[ChannelPolicy, ...] = tuple(policies)

    @property
    def policies(self) -> tuple[ChannelPolicy, ...]:
        """Return the channel policies."""
        return self._policies

    def check_request(self, request: Request) -> None:
        """Raise :class:`SafetyViolation` unless ``request`` may be sent."""
        if not request.is_write:
            return
        self.check_write(int(request.function), request.address, request.value)

    def check_write(self, function: int, address: int, value: int) -> None:
        """Raise :class:`SafetyViolation` unless the write is allowed."""
        desc = f"FC{function:02X} addr=0x{address:04X} value=0x{value:04X}"
        reason = self._reject_reason(function, address, value)
        if reason is not None:
            raise SafetyViolation(f"{desc}: {reason}")

    def _reject_reason(self, function: int, address: int, value: int) -> str | None:
        """Return why a write is rejected, or None if it is allowed."""
        is_coil = function == FunctionCode.WRITE_SINGLE_COIL
        is_register = function == FunctionCode.WRITE_SINGLE_REGISTER

        if is_coil and ADDR_RELAY_BASE <= address < ADDR_RELAY_BASE + NUM_CHANNELS:
            policy = self._policies[address - ADDR_RELAY_BASE]
            if value == COIL_OFF:
                return None  # Off is always allowed.
            if value == COIL_ON and policy.usage == ChannelUsage.SWITCH:
                return None
            return f"coil value not allowed for {policy.usage} channel"

        if is_coil and ADDR_FLASH_ON_BASE <= address < ADDR_FLASH_ON_BASE + NUM_CHANNELS:
            policy = self._policies[address - ADDR_FLASH_ON_BASE]
            if policy.usage.is_pulse and PULSE_TICKS_MIN <= value <= policy.pulse_ticks:
                return None
            return f"flash-on not allowed for {policy.usage} channel"

        if is_register and (
            ADDR_CONTROL_MODE_BASE <= address < ADDR_CONTROL_MODE_BASE + NUM_CHANNELS
        ):
            policy = self._policies[address - ADDR_CONTROL_MODE_BASE]
            if policy.usage.is_pulse and value == ControlMode.NORMAL:
                return None
            if policy.usage == ChannelUsage.SWITCH and value in _CONTROL_MODE_VALUES:
                return None
            return f"control mode not allowed for {policy.usage} channel"

        return "command is never allowed"

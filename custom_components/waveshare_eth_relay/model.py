"""Typed view of the config entry options (SPEC section 4).

Pure module: converts the JSON-like options dict into immutable dataclasses
with defaults and validation, and back. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from .guard import DURATION_MAX_S, DURATION_MIN_S, ChannelPolicy, ChannelUsage, duration_to_ticks
from .protocol import NUM_CHANNELS, ControlMode

NUM_INPUTS: Final = 8
NUM_GROUPS: Final = 4

SCAN_INTERVAL_MIN: Final = 0.25
SCAN_INTERVAL_MAX: Final = 10.0
SCAN_INTERVAL_DEFAULT: Final = 1.0
DURATION_DEFAULT: Final = 1.0
GROUP_PAUSE_MIN: Final = 0.0
GROUP_PAUSE_MAX: Final = 10.0
GROUP_PAUSE_DEFAULT: Final = 1.0
DOOR_OPENER_WARN_S: Final = 5.0

# option keys
OPT_SCAN_INTERVAL: Final = "scan_interval"
OPT_CHANNELS: Final = "channels"
OPT_INPUTS: Final = "inputs"
OPT_GROUPS: Final = "groups"


class Edge(StrEnum):
    """Input edge that triggers a pulse."""

    RISING = "rising"
    FALLING = "falling"


class InputType(StrEnum):
    """Device type of a digital input."""

    NONE = "none"
    DOOR = "door"
    WINDOW = "window"
    OPENING = "opening"
    MOTION = "motion"
    BUTTON = "button"


@dataclass(frozen=True, slots=True)
class ChannelConfig:
    """Configuration of one relay channel (index 0-7)."""

    index: int
    name: str
    usage: ChannelUsage = ChannelUsage.DISABLED
    duration: float = DURATION_DEFAULT
    group: int | None = None  # 1-4
    trigger_input: int | None = None  # 1-8
    trigger_edge: Edge = Edge.RISING
    coupling: ControlMode = ControlMode.NORMAL

    @property
    def number(self) -> int:
        """Return the 1-based channel number."""
        return self.index + 1

    @property
    def ticks(self) -> int:
        """Return the pulse length in 100 ms ticks."""
        return duration_to_ticks(self.duration)

    @property
    def pulse_seconds(self) -> float:
        """Return the effective pulse length in seconds (after rounding)."""
        return self.ticks / 10

    @property
    def is_pulse(self) -> bool:
        """Return True for pulse and door opener channels."""
        return self.usage.is_pulse

    @property
    def active(self) -> bool:
        """Return True unless the channel is disabled."""
        return self.usage is not ChannelUsage.DISABLED

    @property
    def target_mode(self) -> ControlMode | None:
        """Return the control mode the module must have, None if untouched."""
        if self.is_pulse:
            return ControlMode.NORMAL
        if self.usage is ChannelUsage.SWITCH:
            return self.coupling
        return None

    @property
    def policy(self) -> ChannelPolicy:
        """Return the guard policy of this channel."""
        return ChannelPolicy(self.usage, self.ticks if self.is_pulse else 0)


@dataclass(frozen=True, slots=True)
class InputConfig:
    """Configuration of one digital input (index 0-7)."""

    index: int
    name: str
    enabled: bool = False
    device_type: InputType = InputType.NONE
    inverted: bool = False

    @property
    def number(self) -> int:
        """Return the 1-based input number."""
        return self.index + 1


@dataclass(frozen=True, slots=True)
class EntryConfig:
    """All options of a config entry."""

    scan_interval: float = SCAN_INTERVAL_DEFAULT
    channels: tuple[ChannelConfig, ...] = field(
        default_factory=lambda: tuple(default_channel(i) for i in range(NUM_CHANNELS))
    )
    inputs: tuple[InputConfig, ...] = field(
        default_factory=lambda: tuple(default_input(i) for i in range(NUM_INPUTS))
    )
    group_pauses: tuple[float, ...] = (GROUP_PAUSE_DEFAULT,) * NUM_GROUPS

    @property
    def policies(self) -> list[ChannelPolicy]:
        """Return the guard policies for all channels."""
        return [channel.policy for channel in self.channels]

    def group_pause(self, group: int) -> float:
        """Return the pause after a pulse for group 1-4."""
        return self.group_pauses[group - 1]

    def group_members(self, group: int) -> list[ChannelConfig]:
        """Return the active channels assigned to group 1-4."""
        return [c for c in self.channels if c.active and c.group == group]


def default_channel(index: int) -> ChannelConfig:
    """Return the default configuration of channel ``index``."""
    return ChannelConfig(index=index, name=f"Relais {index + 1}")


def default_input(index: int) -> InputConfig:
    """Return the default configuration of input ``index``."""
    return InputConfig(index=index, name=f"Eingang {index + 1}")


class ConfigValidationError(ValueError):
    """Options violate a rule from SPEC 4.2; ``key`` is the error key."""

    def __init__(self, key: str, field_name: str = "base") -> None:
        """Store the translation key and the affected form field."""
        super().__init__(key)
        self.key = key
        self.field = field_name


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _opt_int(value: Any) -> int | None:
    if value in (None, "", "none", 0, "0"):
        return None
    return int(value)


def channel_from_dict(index: int, data: Mapping[str, Any]) -> ChannelConfig:
    """Build a channel config from stored options (tolerant of missing keys)."""
    base = default_channel(index)
    return ChannelConfig(
        index=index,
        name=str(data.get("name") or base.name),
        usage=ChannelUsage(data.get("usage", base.usage)),
        duration=_clamp(float(data.get("duration", base.duration)), DURATION_MIN_S, DURATION_MAX_S),
        group=_opt_int(data.get("group")),
        trigger_input=_opt_int(data.get("trigger_input")),
        trigger_edge=Edge(data.get("trigger_edge", base.trigger_edge)),
        coupling=ControlMode(int(data.get("coupling", base.coupling))),
    )


def channel_to_dict(channel: ChannelConfig) -> dict[str, Any]:
    """Serialise a channel config for the options dict."""
    return {
        "name": channel.name,
        "usage": str(channel.usage),
        "duration": channel.duration,
        "group": channel.group or 0,
        "trigger_input": channel.trigger_input or 0,
        "trigger_edge": str(channel.trigger_edge),
        "coupling": int(channel.coupling),
    }


def input_from_dict(index: int, data: Mapping[str, Any]) -> InputConfig:
    """Build an input config from stored options."""
    base = default_input(index)
    return InputConfig(
        index=index,
        name=str(data.get("name") or base.name),
        enabled=bool(data.get("enabled", base.enabled)),
        device_type=InputType(data.get("device_type", base.device_type)),
        inverted=bool(data.get("inverted", base.inverted)),
    )


def input_to_dict(config: InputConfig) -> dict[str, Any]:
    """Serialise an input config for the options dict."""
    return {
        "name": config.name,
        "enabled": config.enabled,
        "device_type": str(config.device_type),
        "inverted": config.inverted,
    }


def entry_from_options(options: Mapping[str, Any]) -> EntryConfig:
    """Parse the options dict of a config entry."""
    channels = options.get(OPT_CHANNELS) or []
    inputs = options.get(OPT_INPUTS) or []
    groups = options.get(OPT_GROUPS) or []
    return EntryConfig(
        scan_interval=_clamp(
            float(options.get(OPT_SCAN_INTERVAL, SCAN_INTERVAL_DEFAULT)),
            SCAN_INTERVAL_MIN,
            SCAN_INTERVAL_MAX,
        ),
        channels=tuple(
            channel_from_dict(i, channels[i] if i < len(channels) else {})
            for i in range(NUM_CHANNELS)
        ),
        inputs=tuple(
            input_from_dict(i, inputs[i] if i < len(inputs) else {}) for i in range(NUM_INPUTS)
        ),
        group_pauses=tuple(
            _clamp(
                float((groups[i] if i < len(groups) else {}).get("pause", GROUP_PAUSE_DEFAULT)),
                GROUP_PAUSE_MIN,
                GROUP_PAUSE_MAX,
            )
            for i in range(NUM_GROUPS)
        ),
    )


def entry_to_options(config: EntryConfig) -> dict[str, Any]:
    """Serialise an entry config to an options dict."""
    return {
        OPT_SCAN_INTERVAL: config.scan_interval,
        OPT_CHANNELS: [channel_to_dict(c) for c in config.channels],
        OPT_INPUTS: [input_to_dict(i) for i in config.inputs],
        OPT_GROUPS: [{"pause": pause} for pause in config.group_pauses],
    }


def validate_channel(channel: ChannelConfig, config: EntryConfig) -> None:
    """Raise :class:`ConfigValidationError` if the channel violates SPEC 4.2."""
    if not channel.active:
        return
    if channel.group is not None and not 1 <= channel.group <= NUM_GROUPS:
        raise ConfigValidationError("invalid_group", "group")
    if channel.is_pulse:
        if not DURATION_MIN_S <= channel.duration <= DURATION_MAX_S:
            raise ConfigValidationError("invalid_duration", "duration")
        if channel.coupling is not ControlMode.NORMAL:
            raise ConfigValidationError("coupling_only_switch", "coupling")
        if channel.trigger_input is not None:
            if not 1 <= channel.trigger_input <= NUM_INPUTS:
                raise ConfigValidationError("invalid_input", "trigger_input")
            if not config.inputs[channel.trigger_input - 1].enabled:
                raise ConfigValidationError("trigger_input_disabled", "trigger_input")
    if channel.usage is ChannelUsage.SWITCH:
        if channel.trigger_input is not None:
            raise ConfigValidationError("trigger_only_pulse", "trigger_input")
        if channel.group is not None and channel.coupling is not ControlMode.NORMAL:
            raise ConfigValidationError("group_requires_normal_mode", "coupling")


def validate_input_change(new: InputConfig, config: EntryConfig) -> None:
    """Disabling an input that triggers a channel is not allowed."""
    if new.enabled:
        return
    for channel in config.channels:
        if channel.is_pulse and channel.trigger_input == new.number:
            raise ConfigValidationError("input_used_as_trigger", "enabled")


def validate_entry(config: EntryConfig) -> None:
    """Validate all channels of an entry config."""
    for channel in config.channels:
        validate_channel(channel, config)

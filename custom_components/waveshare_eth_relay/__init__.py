"""The Waveshare ETH Relay integration."""

from __future__ import annotations

import logging

from awesomeversion import AwesomeVersion
from homeassistant.const import CONF_HOST, CONF_PORT, Platform, __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.util.hass_dict import HassKey

from .client import RelayClient, RelayCommunicationError
from .const import CONF_DEVICE_NAME, DOMAIN, MIN_HA_VERSION
from .controller import RelayController
from .coordinator import RelayCoordinator
from .guard import ChannelUsage, Guard
from .interlock import Interlock, LockSpec
from .mode_writes import ModeWriteBudget
from .model import ConfigValidationError, EntryConfig, entry_from_options, validate_entry
from .protocol import format_firmware
from .runtime import RelayConfigEntry, RelayRuntime
from .safety import SafetyMonitor, StartupSafetyError
from .watchdog import PulseWatchdog

_LOGGER = logging.getLogger(__name__)

# host:port -> budget; kept across reloads and setup retries (DECISIONS D-024)
MODE_BUDGETS: HassKey[dict[str, ModeWriteBudget]] = HassKey(f"{DOMAIN}_mode_budgets")

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LOCK,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: RelayConfigEntry) -> bool:
    """Set up the module: connect, secure it, then create entities."""
    if AwesomeVersion(HA_VERSION) < AwesomeVersion(MIN_HA_VERSION):
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="ha_too_old",
            translation_placeholders={"minimum": MIN_HA_VERSION, "current": HA_VERSION},
        )

    config = entry_from_options(entry.options)
    try:
        validate_entry(config)
    except ConfigValidationError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="invalid_options",
            translation_placeholders={"error": err.key},
        ) from err

    client = RelayClient(entry.data[CONF_HOST], entry.data[CONF_PORT], Guard(config.policies))
    try:
        firmware = format_firmware(await client.read_firmware())
    except RelayCommunicationError as err:
        await client.close()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err

    coordinator = RelayCoordinator(hass, entry, client, config)
    interlock = Interlock(_lock_specs(config))
    watchdog = PulseWatchdog(
        {c.index: c.pulse_seconds for c in config.channels if c.is_pulse}, config.scan_interval
    )
    controller = RelayController(
        hass, client, coordinator, config, interlock=interlock, watchdog=watchdog
    )
    safety = SafetyMonitor(
        hass,
        entry.entry_id,
        client=client,
        coordinator=coordinator,
        controller=controller,
        config=config,
        watchdog=watchdog,
        interlock=interlock,
        mode_budget=hass.data.setdefault(MODE_BUDGETS, {}).setdefault(
            f"{client.host}:{client.port}", ModeWriteBudget()
        ),
    )
    entry.runtime_data = RelayRuntime(
        client=client,
        config=config,
        coordinator=coordinator,
        controller=controller,
        safety=safety,
        firmware=firmware,
        device_name=entry.data.get(CONF_DEVICE_NAME, entry.title),
    )
    entry.async_on_unload(client.close)
    entry.async_on_unload(controller.async_shutdown)
    entry.async_on_unload(safety.shutdown)

    # SPEC 6.4: secure the module before any entity becomes available.
    try:
        await safety.async_startup()
    except StartupSafetyError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="startup_safety_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    coordinator.add_poll_hook(safety.async_on_poll)
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RelayConfigEntry) -> bool:
    """Unload the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _lock_specs(config: EntryConfig) -> dict[int, LockSpec]:
    return {
        c.index: LockSpec(pulse=c.is_pulse, group=c.group, switch=c.usage is ChannelUsage.SWITCH)
        for c in config.channels
        if c.active
    }

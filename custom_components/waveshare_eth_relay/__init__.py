"""The Waveshare ETH Relay integration."""

from __future__ import annotations

import logging

from awesomeversion import AwesomeVersion
from homeassistant.const import CONF_HOST, CONF_PORT, Platform, __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady

from .client import RelayClient, RelayCommunicationError
from .const import CONF_DEVICE_NAME, DOMAIN, MIN_HA_VERSION
from .controller import RelayController
from .coordinator import RelayCoordinator
from .guard import Guard
from .model import ConfigValidationError, entry_from_options, validate_entry
from .protocol import format_firmware
from .runtime import RelayConfigEntry, RelayRuntime

_LOGGER = logging.getLogger(__name__)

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
    controller = RelayController(hass, client, coordinator, config)
    entry.runtime_data = RelayRuntime(
        client=client,
        config=config,
        coordinator=coordinator,
        controller=controller,
        firmware=firmware,
        device_name=entry.data.get(CONF_DEVICE_NAME, entry.title),
    )
    entry.async_on_unload(client.close)
    entry.async_on_unload(controller.async_shutdown)

    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RelayConfigEntry) -> bool:
    """Unload the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

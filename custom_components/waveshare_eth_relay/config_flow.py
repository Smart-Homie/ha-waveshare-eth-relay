"""Config flow, reconfigure flow and options flow (SPEC section 4)."""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector
import probatio as vol

from .client import RelayClient, RelayConnectionError, RelayResponseError
from .const import CONF_DEVICE_NAME, DEFAULT_NAME, DEFAULT_PORT, DOMAIN
from .guard import DURATION_MAX_S, DURATION_MIN_S, ChannelPolicy, ChannelUsage, Guard
from .model import (
    DOOR_OPENER_WARN_S,
    GROUP_PAUSE_MAX,
    GROUP_PAUSE_MIN,
    NUM_GROUPS,
    NUM_INPUTS,
    SCAN_INTERVAL_MAX,
    SCAN_INTERVAL_MIN,
    ChannelConfig,
    ConfigValidationError,
    Edge,
    EntryConfig,
    InputConfig,
    InputType,
    entry_from_options,
    entry_to_options,
    validate_channel,
    validate_input_change,
)
from .protocol import NUM_CHANNELS, ControlMode

_LOGGER = logging.getLogger(__name__)

NONE = "0"
COUPLING_KEYS = {
    ControlMode.NORMAL: "normal",
    ControlMode.LINKAGE: "linkage",
    ControlMode.TOGGLE: "toggle",
    ControlMode.EDGE: "edge",
}
COUPLING_BY_KEY = {key: mode for mode, key in COUPLING_KEYS.items()}


async def async_read_firmware(host: str, port: int) -> int:
    """Connect and read the firmware register; raises client errors."""
    # A guard that allows nothing but "off": this client never writes.
    client = RelayClient(host, port, Guard([ChannelPolicy()] * NUM_CHANNELS))
    try:
        return await client.read_firmware()
    finally:
        await client.close()


def _connection_schema(host: str = "", port: int = DEFAULT_PORT) -> dict[Any, Any]:
    return {
        vol.Required(CONF_HOST, default=host): selector.TextSelector(),
        vol.Required(CONF_PORT, default=port): selector.NumberSelector(
            selector.NumberSelectorConfig(min=1, max=65535, mode=selector.NumberSelectorMode.BOX)
        ),
    }


async def _validate_connection(host: str, port: int) -> str | None:
    try:
        await async_read_firmware(host, port)
    except RelayConnectionError:
        return "cannot_connect"
    except RelayResponseError:
        return "invalid_response"
    return None


class WaveshareEthRelayConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a module by host and port."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> WaveshareEthRelayOptionsFlow:
        """Return the options flow."""
        return WaveshareEthRelayOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host, port and name; verify by reading the firmware."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            await self.async_set_unique_id(host)
            self._abort_if_unique_id_configured()
            if (error := await _validate_connection(host, port)) is None:
                name = str(user_input[CONF_DEVICE_NAME]).strip() or DEFAULT_NAME
                return self.async_create_entry(
                    title=name,
                    data={CONF_HOST: host, CONF_PORT: port, CONF_DEVICE_NAME: name},
                    options=entry_to_options(EntryConfig()),
                )
            errors["base"] = error
        schema = vol.Schema(
            {
                **_connection_schema(),
                vol.Required(CONF_DEVICE_NAME, default=DEFAULT_NAME): selector.TextSelector(),
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host/port; the unique id follows the host (F8)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_HOST]).strip()
            port = int(user_input[CONF_PORT])
            if host != entry.unique_id:
                await self.async_set_unique_id(host)
                self._abort_if_unique_id_configured()
            if (error := await _validate_connection(host, port)) is None:
                return self.async_update_reload_and_abort(
                    entry, unique_id=host, data_updates={CONF_HOST: host, CONF_PORT: port}
                )
            errors["base"] = error
        schema = vol.Schema(
            _connection_schema(
                user_input[CONF_HOST] if user_input else entry.data[CONF_HOST],
                int(user_input[CONF_PORT]) if user_input else entry.data[CONF_PORT],
            )
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)


def _select(options: list[str], key: str) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, translation_key=key, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


def _seconds(low: float, high: float, step: float) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=low,
            max=high,
            step=step,
            unit_of_measurement="s",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


class WaveshareEthRelayOptionsFlow(OptionsFlowWithReload):
    """Menu: general, relay channels, inputs, interlock groups."""

    def __init__(self) -> None:
        """Initialise the flow state."""
        self._config: EntryConfig | None = None
        self._index = 0
        self._pending: ChannelConfig | None = None

    @property
    def _cfg(self) -> EntryConfig:
        if self._config is None:
            self._config = entry_from_options(self.config_entry.options)
        return self._config

    def _save(self, config: EntryConfig) -> ConfigFlowResult:
        return self.async_create_entry(data=entry_to_options(config))

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(
            step_id="init", menu_options=["general", "channel_select", "input_select", "groups"]
        )

    # -------------------------------------------------------------- general

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the polling interval."""
        if user_input is not None:
            interval = float(user_input["scan_interval"])
            return self._save(dataclasses.replace(self._cfg, scan_interval=interval))
        schema = vol.Schema(
            {
                vol.Required("scan_interval", default=self._cfg.scan_interval): _seconds(
                    SCAN_INTERVAL_MIN, SCAN_INTERVAL_MAX, 0.05
                )
            }
        )
        return self.async_show_form(step_id="general", data_schema=schema)

    # ------------------------------------------------------------- channels

    async def async_step_channel_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the relay channel to edit."""
        if user_input is not None:
            self._index = int(user_input["channel"]) - 1
            return await self.async_step_channel()
        options = [
            selector.SelectOptionDict(
                value=str(c.number), label=f"{c.number}: {c.name} ({c.usage.value})"
            )
            for c in self._cfg.channels
        ]
        schema = vol.Schema(
            {
                vol.Required("channel", default="1"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.LIST
                    )
                )
            }
        )
        return self.async_show_form(step_id="channel_select", data_schema=schema)

    async def async_step_channel(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit one relay channel."""
        current = self._cfg.channels[self._index]
        errors: dict[str, str] = {}
        if user_input is not None:
            candidate = ChannelConfig(
                index=self._index,
                name=str(user_input["name"]).strip() or current.name,
                usage=ChannelUsage(user_input["usage"]),
                duration=round(float(user_input["duration"]), 1),
                group=int(user_input["group"]) or None,
                trigger_input=int(user_input["trigger_input"]) or None,
                trigger_edge=Edge(user_input["trigger_edge"]),
                coupling=COUPLING_BY_KEY[user_input["coupling"]],
            )
            try:
                validate_channel(candidate, self._cfg)
            except ConfigValidationError as err:
                errors[err.field] = err.key
            else:
                self._pending = candidate
                if candidate.usage is ChannelUsage.SWITCH and current.usage is not (
                    ChannelUsage.SWITCH
                ):
                    return await self.async_step_confirm_switch()
                if (
                    candidate.usage is ChannelUsage.DOOR_OPENER
                    and candidate.duration > DOOR_OPENER_WARN_S
                ):
                    return await self.async_step_confirm_long_pulse()
                return self._store_pending()
        schema = vol.Schema(
            {
                vol.Required("name", default=current.name): selector.TextSelector(),
                vol.Required("usage", default=current.usage.value): _select(
                    [u.value for u in ChannelUsage], "usage"
                ),
                vol.Required("duration", default=current.duration): _seconds(
                    DURATION_MIN_S, DURATION_MAX_S, 0.1
                ),
                vol.Required("group", default=str(current.group or 0)): _select(
                    [NONE, *[str(g) for g in range(1, NUM_GROUPS + 1)]], "group"
                ),
                vol.Required("trigger_input", default=str(current.trigger_input or 0)): _select(
                    [NONE, *[str(i) for i in range(1, NUM_INPUTS + 1)]], "trigger_input"
                ),
                vol.Required("trigger_edge", default=current.trigger_edge.value): _select(
                    [e.value for e in Edge], "trigger_edge"
                ),
                vol.Required("coupling", default=COUPLING_KEYS[current.coupling]): _select(
                    list(COUPLING_KEYS.values()), "coupling"
                ),
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="channel",
            data_schema=schema,
            errors=errors,
            description_placeholders={"channel": str(current.number)},
        )

    async def async_step_confirm_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Warning: a switch channel has no time limit."""
        return self._confirm("confirm_switch", user_input)

    async def async_step_confirm_long_pulse(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Warning: door opener pulse longer than 5 s."""
        return self._confirm("confirm_long_pulse", user_input)

    def _confirm(self, step_id: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        assert self._pending is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is True:
                return self._store_pending()
            errors["confirm"] = "confirm_required"
        schema = vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()})
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "channel": str(self._pending.number),
                "duration": f"{self._pending.pulse_seconds:.1f}",
            },
        )

    def _store_pending(self) -> ConfigFlowResult:
        assert self._pending is not None
        channels = list(self._cfg.channels)
        channels[self._pending.index] = self._pending
        return self._save(dataclasses.replace(self._cfg, channels=tuple(channels)))

    # --------------------------------------------------------------- inputs

    async def async_step_input_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the input to edit."""
        if user_input is not None:
            self._index = int(user_input["input"]) - 1
            return await self.async_step_input()
        options = [
            selector.SelectOptionDict(
                value=str(i.number),
                label=f"{i.number}: {i.name} ({'on' if i.enabled else 'off'})",
            )
            for i in self._cfg.inputs
        ]
        schema = vol.Schema(
            {
                vol.Required("input", default="1"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.LIST
                    )
                )
            }
        )
        return self.async_show_form(step_id="input_select", data_schema=schema)

    async def async_step_input(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit one input."""
        current = self._cfg.inputs[self._index]
        errors: dict[str, str] = {}
        if user_input is not None:
            candidate = InputConfig(
                index=self._index,
                name=str(user_input["name"]).strip() or current.name,
                enabled=bool(user_input["enabled"]),
                device_type=InputType(user_input["device_type"]),
                inverted=bool(user_input["inverted"]),
            )
            try:
                validate_input_change(candidate, self._cfg)
            except ConfigValidationError as err:
                errors[err.field] = err.key
            else:
                inputs = list(self._cfg.inputs)
                inputs[self._index] = candidate
                return self._save(dataclasses.replace(self._cfg, inputs=tuple(inputs)))
        schema = vol.Schema(
            {
                vol.Required("enabled", default=current.enabled): selector.BooleanSelector(),
                vol.Required("name", default=current.name): selector.TextSelector(),
                vol.Required("device_type", default=current.device_type.value): _select(
                    [t.value for t in InputType], "device_type"
                ),
                vol.Required("inverted", default=current.inverted): selector.BooleanSelector(),
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="input",
            data_schema=schema,
            errors=errors,
            description_placeholders={"input": str(current.number)},
        )

    # --------------------------------------------------------------- groups

    async def async_step_groups(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit the pause after a pulse per interlock group."""
        if user_input is not None:
            pauses = tuple(float(user_input[f"pause_{g}"]) for g in range(1, NUM_GROUPS + 1))
            return self._save(dataclasses.replace(self._cfg, group_pauses=pauses))
        schema = vol.Schema(
            {
                vol.Required(f"pause_{g}", default=self._cfg.group_pause(g)): _seconds(
                    GROUP_PAUSE_MIN, GROUP_PAUSE_MAX, 0.1
                )
                for g in range(1, NUM_GROUPS + 1)
            }
        )
        return self.async_show_form(step_id="groups", data_schema=schema)

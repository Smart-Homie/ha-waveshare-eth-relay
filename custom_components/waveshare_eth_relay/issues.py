"""Repair issue helpers (SPEC 6.3, 6.4)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN


def watchdog_issue_id(entry_id: str, channel: int) -> str:
    """Return the issue id for a watchdog intervention (channel 1-8)."""
    return f"watchdog_{entry_id}_{channel}"


def mode_drift_issue_id(entry_id: str, channel: int) -> str:
    """Return the issue id for a corrected control mode (channel 1-8)."""
    return f"mode_drift_{entry_id}_{channel}"


def disabled_channel_issue_id(entry_id: str, channel: int) -> str:
    """Return the issue id for a disabled channel that is not idle (F5)."""
    return f"disabled_channel_{entry_id}_{channel}"


def group_conflict_issue_id(entry_id: str, group: int) -> str:
    """Return the issue id for a group with several switches on (F6)."""
    return f"group_conflict_{entry_id}_{group}"


def create_issue(
    hass: HomeAssistant,
    issue_id: str,
    translation_key: str,
    placeholders: dict[str, str],
    *,
    severity: ir.IssueSeverity,
    fixable: bool,
) -> None:
    """Create or update a repair issue."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=fixable,
        is_persistent=False,
        severity=severity,
        translation_key=translation_key,
        translation_placeholders=placeholders,
    )


def delete_issue(hass: HomeAssistant, issue_id: str) -> None:
    """Remove a repair issue if present."""
    ir.async_delete_issue(hass, DOMAIN, issue_id)

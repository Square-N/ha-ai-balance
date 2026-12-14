"""Diagnostics support, secrets always redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, SECRET_KEYS


def _redact(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: "**REDACTED**" if key in SECRET_KEYS else value
        for key, value in data.items()
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None:
        return {"entry": {"title": entry.title, "data": _redact(entry.data)}}

    snapshot = coordinator.data
    return {
        "entry": {
            "title": entry.title,
            "data": _redact(entry.data),
            "options": dict(entry.options),
        },
        "last_update_success": coordinator.last_update_success,
        "last_success": coordinator.last_success.isoformat()
        if coordinator.last_success
        else None,
        "provider": coordinator.provider.key,
        "unofficial_api": coordinator.provider.unofficial,
        "snapshot": {
            "available_flag": snapshot.available_flag,
            "items": [asdict(item) for item in snapshot.items],
            "raw": snapshot.raw,
        }
        if snapshot
        else None,
    }

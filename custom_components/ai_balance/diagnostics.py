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
    quotas = []
    if snapshot:
        for quota in snapshot.quotas:
            quotas.append(
                {
                    "window": quota.window,
                    "label": quota.label,
                    "unit": quota.unit,
                    "used": quota.used,
                    "quota": quota.quota,
                    "remaining": quota.remaining,
                    "enabled_default": quota.enabled_default,
                    "translation_key": quota.translation_key,
                    "reset_time": quota.reset_time.isoformat()
                    if quota.reset_time
                    else None,
                    "subscribe_time": quota.subscribe_time.isoformat()
                    if quota.subscribe_time
                    else None,
                    "extra": quota.extra,
                }
            )
    plan = snapshot.plan if snapshot else None
    plan_data = None
    if plan is not None:
        plan_data = {
            "plan_type": plan.plan_type,
            "status": plan.status,
            "remaining_days": plan.remaining_days,
            "start_time": plan.start_time.isoformat() if plan.start_time else None,
            "end_time": plan.end_time.isoformat() if plan.end_time else None,
            "auto_renew": plan.auto_renew,
            "instance_code": plan.instance_code,
            "extra": plan.extra,
        }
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
            "quotas": quotas,
            "plan": plan_data,
            "raw": snapshot.raw,
        }
        if snapshot
        else None,
    }

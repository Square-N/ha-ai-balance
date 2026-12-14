"""AI Balance integration setup."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_PROVIDER, DOMAIN, PLATFORMS
from .coordinator import BalanceCoordinator
from .providers import get_provider_class


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    key = str(entry.data[CONF_PROVIDER])
    provider = get_provider_class(key)(
        async_get_clientsession(hass), entry.data
    )
    coordinator = BalanceCoordinator(hass, entry, provider)

    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded

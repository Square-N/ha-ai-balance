"""Data update coordinator: one per config entry, fully isolated."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)
from .providers.base import (
    BalanceSnapshot,
    BaseProvider,
    ProviderAuthError,
    ProviderError,
)

_LOGGER = logging.getLogger(__name__)


class BalanceCoordinator(DataUpdateCoordinator[BalanceSnapshot]):
    """Polls exactly one provider for exactly one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        provider: BaseProvider,
    ) -> None:
        self.entry = entry
        self.provider = provider
        self.last_success: datetime | None = None
        interval_minutes = int(
            entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}:{entry.title}",
            update_interval=timedelta(minutes=interval_minutes),
        )

    async def _async_update_data(self) -> BalanceSnapshot:
        try:
            snapshot = await self.provider.async_fetch()
        except ProviderAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ProviderError as err:
            raise UpdateFailed(str(err)) from err
        self.last_success = dt_util.utcnow()
        return snapshot

"""Manual refresh button."""

from __future__ import annotations

import time

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, MANUAL_REFRESH_COOLDOWN_SECONDS
from .coordinator import BalanceCoordinator
from .entity import AiBalanceEntity


class RefreshButton(AiBalanceEntity, ButtonEntity):
    """Force a provider refresh, e.g. from a state2mqtt-driven automation."""

    _attr_name = "刷新"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: BalanceCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_refresh"
        self.entity_id = f"button.{self._slug}_refresh"
        self._last_press: float | None = None

    @property
    def available(self) -> bool:
        """Keep the recovery button pressable even while polling is failing."""

        return True

    async def async_press(self) -> None:
        now = time.monotonic()
        if (
            self._last_press is not None
            and now - self._last_press < MANUAL_REFRESH_COOLDOWN_SECONDS
        ):
            return
        self._last_press = now
        await self.coordinator.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator: BalanceCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([RefreshButton(coordinator, entry)])

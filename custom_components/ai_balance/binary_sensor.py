"""Low balance binary sensor (opt-in threshold per entry)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_LOW_BALANCE_THRESHOLD,
    DEFAULT_LOW_BALANCE_THRESHOLD,
    DOMAIN,
)
from .coordinator import BalanceCoordinator
from .entity import AiBalanceEntity


class LowBalanceBinarySensor(AiBalanceEntity, BinarySensorEntity):
    """On when the primary currency's available balance hits the threshold."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_name = "低余额"
    _attr_icon = "mdi:alert-outline"

    def __init__(self, coordinator: BalanceCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._threshold = float(
            entry.options.get(CONF_LOW_BALANCE_THRESHOLD) or DEFAULT_LOW_BALANCE_THRESHOLD
        )
        self._attr_unique_id = f"{entry.entry_id}_low_balance"
        self.entity_id = f"binary_sensor.{self._slug}_low_balance"

    @property
    def _primary(self):
        snapshot = self.coordinator.data
        if not snapshot or not snapshot.items:
            return None
        return snapshot.items[0]

    @property
    def is_on(self) -> bool | None:
        item = self._primary
        if item is None or item.available is None:
            return None
        return item.available <= self._threshold

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        item = self._primary
        return {
            "threshold": self._threshold,
            "currency": item.currency if item else None,
            "available": item.available if item else None,
        }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator: BalanceCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not coordinator.provider.has_monetary_balance:
        return
    async_add_entities([LowBalanceBinarySensor(coordinator, entry)])

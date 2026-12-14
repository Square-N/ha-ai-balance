"""Shared entity base."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BalanceCoordinator


class AiBalanceEntity(CoordinatorEntity[BalanceCoordinator]):
    """One entity belonging to one provider config entry."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BalanceCoordinator,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="AI Balance",
            model=coordinator.provider.label,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=coordinator.provider.docs_url or None,
        )

    @property
    def _slug(self) -> str:
        return str(self._entry.data.get("provider") or self.coordinator.provider.key)

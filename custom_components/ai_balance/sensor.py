"""Balance sensors: monetary, native currency, no long-term statistics."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import BalanceCoordinator
from .entity import AiBalanceEntity
from .providers.base import BalanceItem, BalanceSnapshot, QuotaItem



def _find_item(snapshot: BalanceSnapshot | None, currency: str) -> BalanceItem | None:
    if snapshot is None:
        return None
    return next((item for item in snapshot.items if item.currency == currency), None)


class BalanceSensor(AiBalanceEntity, SensorEntity):
    """Available balance in the provider's native currency."""

    # MONETARY only permits state_class TOTAL. A balance can go up and down,
    # so TOTAL would make Home Assistant's running "sum" meaningless. Leaving
    # state_class unset keeps recorder history but opts out of statistics.
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: BalanceCoordinator,
        entry: ConfigEntry,
        item: BalanceItem,
        single_currency: bool,
    ) -> None:
        super().__init__(coordinator, entry)
        self._currency = item.currency
        self._attr_unique_id = f"{entry.entry_id}_balance_{item.currency}"
        self._attr_native_unit_of_measurement = item.currency
        if single_currency:
            self._attr_name = "余额"
            self.entity_id = f"sensor.{self._slug}_balance"
        else:
            self._attr_name = f"余额（{item.currency}）"
            self.entity_id = f"sensor.{self._slug}_balance_{item.currency.lower()}"

    @property
    def native_value(self) -> float | None:
        item = _find_item(self.coordinator.data, self._currency)
        return item.available if item else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        attrs: dict[str, object] = {
            "provider": self.coordinator.data.provider if self.coordinator.data else self._slug,
            "currency": self._currency,
            "unofficial_api": self.coordinator.provider.unofficial,
        }
        if self.coordinator.data and self.coordinator.data.available_flag is not None:
            attrs["provider_reports_available"] = self.coordinator.data.available_flag
        item = _find_item(self.coordinator.data, self._currency)
        if item:
            attrs.update(item.as_attributes())
        return attrs


class TotalSpentSensor(AiBalanceEntity, SensorEntity):
    """Provider-reported lifetime spend (only where the API exposes it)."""

    _attr_device_class = SensorDeviceClass.MONETARY
    # A never-decreasing lifetime counter is exactly what TOTAL expects.
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_name = "累计消费"

    def __init__(
        self,
        coordinator: BalanceCoordinator,
        entry: ConfigEntry,
        item: BalanceItem,
        single_currency: bool,
    ) -> None:
        super().__init__(coordinator, entry)
        self._currency = item.currency
        self._attr_unique_id = f"{entry.entry_id}_total_spent_{item.currency}"
        self._attr_native_unit_of_measurement = item.currency
        if single_currency:
            self._attr_name = "累计消费"
            self.entity_id = f"sensor.{self._slug}_total_spent"
        else:
            self._attr_name = f"累计消费（{item.currency}）"
            self.entity_id = f"sensor.{self._slug}_total_spent_{item.currency.lower()}"

    @property
    def native_value(self) -> float | None:
        item = _find_item(self.coordinator.data, self._currency)
        return item.total_spent if item else None


class LastRefreshSensor(AiBalanceEntity, SensorEntity):
    """Timestamp of the last successful provider response."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "最近刷新"
    _attr_icon = "mdi:clock-check-outline"

    def __init__(self, coordinator: BalanceCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_refresh"
        self.entity_id = f"sensor.{self._slug}_last_refresh"

    @property
    def native_value(self):
        return self.coordinator.last_success

    @property
    def available(self) -> bool:
        """A diagnostic timestamp should stay visible when polling fails."""

        return True


class QuotaUsageSensor(AiBalanceEntity, SensorEntity):
    """Used percentage of one rolling quota window (e.g. AFP)."""

    _attr_native_unit_of_measurement = "%"
    _attr_suggested_display_precision = 1
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:gauge"

    def __init__(
        self,
        coordinator: BalanceCoordinator,
        entry: ConfigEntry,
        quota: QuotaItem,
    ) -> None:
        super().__init__(coordinator, entry)
        self._window = quota.window
        self._attr_unique_id = f"{entry.entry_id}_afp_{quota.window}"
        self._attr_name = quota.label
        self.entity_id = f"sensor.{self._slug}_afp_{quota.window}_usage"
        self._attr_entity_registry_enabled_default = quota.enabled_default

    def _quota(self) -> QuotaItem | None:
        snapshot = self.coordinator.data
        if snapshot is None:
            return None
        return next(
            (quota for quota in snapshot.quotas if quota.window == self._window),
            None,
        )

    @property
    def native_value(self) -> float | None:
        quota = self._quota()
        return quota.usage_percent if quota else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        quota = self._quota()
        attrs: dict[str, object] = {
            "provider": self.coordinator.data.provider
            if self.coordinator.data
            else self._slug,
            "window": self._window,
            "unit": quota.unit if quota else None,
            "used": quota.used if quota else None,
            "quota": quota.quota if quota else None,
            "remaining": quota.remaining if quota else None,
        }
        if self.coordinator.data:
            plan_type = self.coordinator.data.raw.get("plan_type")
            if plan_type is not None:
                attrs["plan_type"] = plan_type
        if quota:
            if quota.reset_time:
                attrs["reset_time"] = quota.reset_time.isoformat()
            if quota.subscribe_time:
                attrs["subscribe_time"] = quota.subscribe_time.isoformat()
        return attrs


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator: BalanceCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_currencies: set[str] = set()
    known_total_spent: set[str] = set()
    known_quota_windows: set[str] = set()

    @callback
    def _sync_entities() -> None:
        # The first call happens while the entry is still SETUP_IN_PROGRESS,
        # so only block the unload windows here.
        if entry.state in (
            ConfigEntryState.NOT_LOADED,
            ConfigEntryState.UNLOAD_IN_PROGRESS,
        ):
            return
        snapshot = coordinator.data
        if not snapshot:
            return
        multi = len(snapshot.items) > 1
        new: list[SensorEntity] = []
        for item in snapshot.items:
            if item.currency not in known_currencies:
                known_currencies.add(item.currency)
                new.append(BalanceSensor(coordinator, entry, item, not multi))
            if (
                item.total_spent is not None
                and item.currency not in known_total_spent
            ):
                known_total_spent.add(item.currency)
                new.append(TotalSpentSensor(coordinator, entry, item, not multi))
        if new:
            async_add_entities(new, update_before_add=False)
        new_quota: list[SensorEntity] = []
        for quota in snapshot.quotas:
            if quota.window not in known_quota_windows:
                known_quota_windows.add(quota.window)
                new_quota.append(QuotaUsageSensor(coordinator, entry, quota))
        if new_quota:
            async_add_entities(new_quota, update_before_add=False)

    async_add_entities([LastRefreshSensor(coordinator, entry)], update_before_add=False)
    _sync_entities()
    entry.async_on_unload(coordinator.async_add_listener(_sync_entities))

"""DeepSeek official balance endpoint."""

from __future__ import annotations

from typing import Any

from ..const import CONF_API_KEY
from .base import (
    BalanceItem,
    BalanceSnapshot,
    BaseProvider,
    ProviderAuthError,
    ProviderError,
    USER_AGENT,
    to_float,
)

DEEPSEEK_URL = "https://api.deepseek.com/user/balance"


class DeepSeekProvider(BaseProvider):
    key = "deepseek"
    label = "DeepSeek"
    docs_url = "https://platform.deepseek.com"

    async def async_fetch(self) -> BalanceSnapshot:
        api_key = str(self.config.get(CONF_API_KEY) or "").strip()
        if not api_key:
            raise ProviderAuthError("API key is missing")

        payload = await self._get_json(
            DEEPSEEK_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if not isinstance(payload, dict):
            raise ProviderError("DeepSeek returned an unexpected payload")
        is_available = payload.get("is_available")
        infos = payload.get("balance_infos")
        if not isinstance(is_available, bool) or not isinstance(infos, list):
            raise ProviderError("DeepSeek response is missing is_available or balance_infos")

        items: list[BalanceItem] = []
        for info in infos:
            if not isinstance(info, dict):
                raise ProviderError("DeepSeek balance_infos contains a non-object entry")
            currency = str(info.get("currency") or "").strip().upper()
            if not currency:
                raise ProviderError("DeepSeek balance entry is missing currency")
            items.append(
                BalanceItem(
                    currency=currency,
                    available=to_float(info.get("total_balance")),
                    cash=to_float(info.get("topped_up_balance")),
                    gift=to_float(info.get("granted_balance")),
                    extra={},
                )
            )
        if not items:
            raise ProviderError("DeepSeek returned no balance information")

        return BalanceSnapshot(
            provider=self.key,
            items=items,
            available_flag=is_available,
            raw={"is_available": is_available},
        )

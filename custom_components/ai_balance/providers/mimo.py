"""Xiaomi MiMo pay-as-you-go balance."""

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

MIMO_URL = "https://api.xiaomimimo.com/v1/platform/balance"


class MimoProvider(BaseProvider):
    key = "mimo"
    label = "Xiaomi MiMo"
    docs_url = "https://platform.xiaomimimo.com"

    async def async_fetch(self) -> BalanceSnapshot:
        api_key = str(self.config.get(CONF_API_KEY) or "").strip()
        if not api_key:
            raise ProviderAuthError("API key is missing")

        payload = await self._get_json(
            MIMO_URL,
            headers={
                "api-key": api_key,
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if not isinstance(payload, dict):
            raise ProviderError("MiMo returned an unexpected payload")
        if payload.get("object") != "balance":
            raise ProviderError(f"MiMo unexpected object: {payload.get('object')!r}")
        infos = payload.get("balance_infos")
        if not isinstance(infos, list):
            raise ProviderError("MiMo response is missing balance_infos")

        items: list[BalanceItem] = []
        for info in infos:
            if not isinstance(info, dict):
                raise ProviderError("MiMo balance_infos contains a non-object entry")
            currency = str(info.get("currency") or "").strip().upper()
            if not currency:
                raise ProviderError("MiMo balance entry is missing currency")
            items.append(
                BalanceItem(
                    currency=currency,
                    available=to_float(info.get("total_available")),
                    cash=to_float(info.get("cash_balance")),
                    gift=to_float(info.get("gift_balance")),
                    credit=to_float(info.get("credit_limit")),
                    frozen=to_float(info.get("frozen_balance")),
                    extra={"credit_available": to_float(info.get("credit_available"))},
                )
            )
        if not items:
            raise ProviderError("MiMo returned no balance information")

        is_available = payload.get("is_available")
        return BalanceSnapshot(
            provider=self.key,
            items=items,
            available_flag=is_available if isinstance(is_available, bool) else None,
            raw={},
        )

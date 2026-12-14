"""Kimi / Moonshot official balance endpoint."""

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
    looks_like_auth_error,
    to_float,
)

KIMI_URL = "https://api.moonshot.cn/v1/users/me/balance"


class KimiProvider(BaseProvider):
    key = "kimi"
    label = "Kimi / Moonshot"
    docs_url = "https://platform.moonshot.cn"

    async def async_fetch(self) -> BalanceSnapshot:
        api_key = str(self.config.get(CONF_API_KEY) or "").strip()
        if not api_key:
            raise ProviderAuthError("API key is missing")

        payload = await self._get_json(
            KIMI_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if not isinstance(payload, dict):
            raise ProviderError("Kimi returned an unexpected payload")
        code = payload.get("code")
        if code != 0 or not payload.get("status"):
            message = str(payload.get("message") or "unknown error")
            error_cls = (
                ProviderAuthError
                if code in (401, 403) or looks_like_auth_error(message)
                else ProviderError
            )
            raise error_cls(f"Kimi error {code}: {self.redact(message)}")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("Kimi response is missing data")

        item = BalanceItem(
            currency="CNY",
            available=to_float(data.get("available_balance")),
            cash=to_float(data.get("cash_balance")),
            voucher=to_float(data.get("voucher_balance")),
        )
        return BalanceSnapshot(
            provider=self.key,
            items=[item],
            available_flag=True,
            raw={},
        )

"""GLM / Z.AI console balance (undocumented endpoint)."""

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

GLM_URL = "https://www.bigmodel.cn/api/biz/account/query-customer-account-report"


class GlmProvider(BaseProvider):
    key = "glm"
    label = "GLM / Z.AI"
    docs_url = "https://open.bigmodel.cn"
    unofficial = True

    async def async_fetch(self) -> BalanceSnapshot:
        api_key = str(self.config.get(CONF_API_KEY) or "").strip()
        if not api_key:
            raise ProviderAuthError("API key is missing")

        payload = await self._get_json(
            GLM_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if not isinstance(payload, dict):
            raise ProviderError("GLM returned an unexpected payload")
        code = payload.get("code")
        if code != 200 or not payload.get("success"):
            message = str(payload.get("msg") or payload.get("message") or "unknown error")
            error_cls = (
                ProviderAuthError
                if code in (401, 403) or looks_like_auth_error(message)
                else ProviderError
            )
            raise error_cls(f"GLM error {code}: {self.redact(message)}")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("GLM response is missing data")

        item = BalanceItem(
            currency="CNY",
            available=to_float(data.get("availableBalance")),
            cash=to_float(data.get("balance")),
            gift=to_float(data.get("giveAmount")),
            credit=to_float(data.get("creditBalance")),
            frozen=to_float(data.get("frozenBalance")),
            total_spent=to_float(data.get("totalSpendAmount")),
            extra={
                "recharge_amount": to_float(data.get("rechargeAmount")),
                "credit_status": data.get("creditStatus"),
            },
        )
        return BalanceSnapshot(
            provider=self.key,
            items=[item],
            available_flag=True,
            raw={},
        )

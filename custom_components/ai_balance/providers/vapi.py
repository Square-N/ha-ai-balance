"""V-API / gpt.ge console account balance."""

from __future__ import annotations

from typing import Any, Mapping

from ..const import (
    CONF_ACCESS_TOKEN,
    CONF_QUOTA_PER_USD,
    CONF_USER_ID,
    DEFAULT_VAPI_QUOTA_PER_USD,
)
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

VAPI_URL = "https://api.gpt.ge/api/user/self"


class VapiProvider(BaseProvider):
    key = "vapi"
    label = "V-API"
    docs_url = "https://api.gpt.ge"

    @classmethod
    def unique_id(cls, config: Mapping[str, Any]) -> str:
        user_id = str(config.get(CONF_USER_ID) or "").strip()
        if not user_id:
            raise ProviderAuthError("Console user id is missing")
        return f"user-{user_id}"

    async def async_fetch(self) -> BalanceSnapshot:
        token = str(self.config.get(CONF_ACCESS_TOKEN) or "").strip()
        if not token:
            raise ProviderAuthError("Access token is missing")
        user_id = str(self.config.get(CONF_USER_ID) or "").strip()
        if not user_id:
            raise ProviderAuthError("Console user id is missing")
        per_usd = int(self.config.get(CONF_QUOTA_PER_USD) or DEFAULT_VAPI_QUOTA_PER_USD)
        if per_usd <= 0:
            raise ProviderError(f"quota_per_usd must be positive, got {per_usd}")

        payload = await self._get_json(
            VAPI_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Api-User": user_id,
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        if not isinstance(payload, dict):
            raise ProviderError("V-API returned an unexpected payload")
        if not payload.get("success"):
            message = str(payload.get("message") or "unknown error")
            error_cls = (
                ProviderAuthError if looks_like_auth_error(message) else ProviderError
            )
            raise error_cls(f"V-API: {self.redact(message)}")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError("V-API response is missing data")
        quota = to_float(data.get("quota"))
        if quota is None:
            raise ProviderError("V-API response is missing quota")
        used = to_float(data.get("used_quota"))

        extra = {
            "quota": quota,
            "quota_per_usd": per_usd,
            "request_count": data.get("request_count"),
        }
        if used is not None:
            extra["used_quota"] = used
        item = BalanceItem(
            currency="USD",
            available=quota / per_usd,
            total_spent=used / per_usd if used is not None else None,
            extra=extra,
        )
        return BalanceSnapshot(
            provider=self.key,
            items=[item],
            available_flag=True,
            raw={"quota": quota, "used_quota": used, "quota_per_usd": per_usd},
        )

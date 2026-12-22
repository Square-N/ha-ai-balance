"""Volcengine Ark Agent Plan (AFP quota usage)."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from typing import Any, Mapping
from urllib.parse import quote

from ..const import CONF_ACCESS_KEY_ID, CONF_ACCESS_KEY_SECRET
from .base import (
    BalanceSnapshot,
    BaseProvider,
    ProviderAuthError,
    ProviderError,
    QuotaItem,
    USER_AGENT,
    to_float,
)

ARK_HOST = "ark.cn-beijing.volcengineapi.com"
ARK_REGION = "cn-beijing"
ARK_SERVICE = "ark"
ARK_VERSION = "2024-01-01"
GET_AFP_USAGE_ACTION = "GetAFPUsage"

_AUTH_CODES = {
    "SignatureDoesNotMatch",
    "InvalidAccessKey",
    "InvalidAccessKeyId",
    "InvalidAccessKey.NotFound",
    "AccessKeyDisabled",
    "MissingAuthenticationToken",
    "InvalidAuthorization",
    "AccessDenied",
    "UnauthorizedOperation",
    "Forbidden",
    "Forbidden.RAM",
    "NoPermission",
}

# (response field, window id, sensor label, enabled by default)
_WINDOWS = (
    ("AFPFiveHour", "5h", "5 小时使用率", True),
    ("AFPDaily", "1d", "日使用率", False),
    ("AFPWeekly", "7d", "周使用率", True),
    ("AFPMonthly", "30d", "月使用率", True),
)


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def build_signed_headers(
    access_key_id: str,
    secret_access_key: str,
    *,
    action: str,
    body: bytes,
    version: str = ARK_VERSION,
    host: str = ARK_HOST,
    region: str = ARK_REGION,
    service: str = ARK_SERVICE,
    x_date: str | None = None,
    signed_headers: str = "host;x-content-sha256;x-date",
) -> dict[str, str]:
    """Volcengine V4 HMAC-SHA256 headers for a POST OpenAPI call."""

    now = dt.datetime.now(dt.timezone.utc)
    x_date = x_date or now.strftime("%Y%m%dT%H%M%SZ")
    short = x_date[:8]
    payload_hash = hashlib.sha256(body).hexdigest()

    query = {"Action": action, "Version": version}
    canonical_query = "&".join(
        f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}"
        for k, v in sorted(query.items())
    )
    all_headers = {
        "host": host,
        "x-date": x_date,
        "x-content-sha256": payload_hash,
    }
    canonical_headers = "".join(
        f"{name}:{all_headers[name].strip()}\n"
        for name in signed_headers.split(";")
    )
    canonical_request = "\n".join(
        ["POST", "/", canonical_query, canonical_headers, signed_headers, payload_hash]
    )
    scope = f"{short}/{region}/{service}/request"
    string_to_sign = "\n".join(
        [
            "HMAC-SHA256",
            x_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    key = _hmac(secret_access_key.encode("utf-8"), short)
    key = _hmac(key, region)
    key = _hmac(key, service)
    key = _hmac(key, "request")
    signature = hmac.new(
        key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    authorization = (
        f"HMAC-SHA256 Credential={access_key_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Content-Type": "application/json",
        "Host": host,
        "X-Date": x_date,
        "X-Content-Sha256": payload_hash,
        "Authorization": authorization,
    }


def _ms_to_datetime(value: Any) -> dt.datetime | None:
    """Convert epoch milliseconds to an aware UTC datetime."""

    number = to_float(value)
    if number is None or number <= 0:
        return None
    try:
        return dt.datetime.fromtimestamp(number / 1000, tz=dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


class VolcArkAgentPlanProvider(BaseProvider):
    key = "volc_ark_plan"
    label = "Volcengine Ark Agent Plan"
    docs_url = "https://console.volcengine.com/ark"
    has_monetary_balance = False

    @classmethod
    def unique_id(cls, config: Mapping[str, Any]) -> str:
        access_key_id = str(config.get(CONF_ACCESS_KEY_ID) or "").strip()
        if not access_key_id:
            raise ProviderAuthError("AccessKey ID is missing")
        return f"volc-ark-plan-{access_key_id}"

    async def async_fetch(self) -> BalanceSnapshot:
        access_key_id = str(self.config.get(CONF_ACCESS_KEY_ID) or "").strip()
        secret_access_key = str(
            self.config.get(CONF_ACCESS_KEY_SECRET) or ""
        ).strip()
        if not access_key_id or not secret_access_key:
            raise ProviderAuthError("AccessKey ID or secret is missing")

        body = b"{}"
        headers = build_signed_headers(
            access_key_id,
            secret_access_key,
            action=GET_AFP_USAGE_ACTION,
            body=body,
        )
        headers["Accept"] = "application/json"
        headers["User-Agent"] = USER_AGENT
        payload = await self._post_json_bytes(
            f"https://{ARK_HOST}/?Action={GET_AFP_USAGE_ACTION}&Version={ARK_VERSION}",
            body,
            headers=headers,
            timeout=30,
            allow_4xx_json=True,
        )
        if not isinstance(payload, dict):
            raise ProviderError("Ark returned an unexpected payload")

        metadata = payload.get("ResponseMetadata")
        error = metadata.get("Error") if isinstance(metadata, dict) else None
        if isinstance(error, dict):
            code = str(error.get("Code") or "")
            message = str(error.get("Message") or "unknown error")
            error_cls = (
                ProviderAuthError if code in _AUTH_CODES else ProviderError
            )
            raise error_cls(f"Ark error {code}: {self.redact(message)}")

        result = payload.get("Result")
        if not isinstance(result, dict):
            raise ProviderError("Ark response is missing Result")

        quotas: list[QuotaItem] = []
        for field, window, label, enabled in _WINDOWS:
            entry = result.get(field)
            if not isinstance(entry, dict):
                continue
            quotas.append(
                QuotaItem(
                    window=window,
                    label=label,
                    used=to_float(entry.get("Used")),
                    quota=to_float(entry.get("Quota")),
                    unit="AFP",
                    reset_time=_ms_to_datetime(entry.get("ResetTime")),
                    subscribe_time=_ms_to_datetime(entry.get("SubscribeTime")),
                    enabled_default=enabled,
                )
            )
        if not quotas:
            raise ProviderError("Ark returned no AFP quota windows")

        return BalanceSnapshot(
            provider=self.key,
            items=[],
            quotas=quotas,
            raw={"plan_type": result.get("PlanType")},
        )

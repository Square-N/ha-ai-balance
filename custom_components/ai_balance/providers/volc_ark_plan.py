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
    PlanInfo,
    ProviderAuthError,
    ProviderError,
    QuotaItem,
    USER_AGENT,
    ms_to_datetime,
    to_float,
)

ARK_HOST = "ark.cn-beijing.volcengineapi.com"
ARK_REGION = "cn-beijing"
ARK_SERVICE = "ark"
ARK_VERSION = "2024-01-01"
GET_AFP_USAGE_ACTION = "GetAFPUsage"
GET_PERSONAL_PLAN_ACTION = "GetPersonalPlan"
GET_PERSONAL_PLAN_BODY = b'{"Plan":"AgentPlan"}'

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

# (response field, window id, sensor label, enabled by default, translation key)
_WINDOWS = (
    ("AFPFiveHour", "5h", "5 小时使用率", True, "quota_5h"),
    ("AFPDaily", "1d", "日使用率", False, "quota_daily"),
    ("AFPWeekly", "7d", "周使用率", True, "quota_weekly"),
    ("AFPMonthly", "30d", "月使用率", True, "quota_monthly"),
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


def _iso_to_datetime(value: Any) -> dt.datetime | None:
    """Parse an ISO 8601 timestamp (as returned by GetPersonalPlan)."""

    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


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
        for field, window, label, enabled, translation_key in _WINDOWS:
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
                    reset_time=ms_to_datetime(entry.get("ResetTime")),
                    subscribe_time=ms_to_datetime(entry.get("SubscribeTime")),
                    enabled_default=enabled,
                    translation_key=translation_key,
                )
            )
        if not quotas:
            raise ProviderError("Ark returned no AFP quota windows")

        plan = await self._async_fetch_plan(access_key_id, secret_access_key)

        return BalanceSnapshot(
            provider=self.key,
            items=[],
            quotas=quotas,
            plan=plan,
            raw={"plan_type": result.get("PlanType")},
        )

    async def _async_fetch_plan(
        self, access_key_id: str, secret_access_key: str
    ) -> PlanInfo | None:
        """Fetch plan tier/status/end date; optional, never fails the fetch."""

        body = GET_PERSONAL_PLAN_BODY
        headers = build_signed_headers(
            access_key_id,
            secret_access_key,
            action=GET_PERSONAL_PLAN_ACTION,
            body=body,
        )
        headers["Accept"] = "application/json"
        headers["User-Agent"] = USER_AGENT
        try:
            payload = await self._post_json_bytes(
                f"https://{ARK_HOST}/?Action={GET_PERSONAL_PLAN_ACTION}&Version={ARK_VERSION}",
                body,
                headers=headers,
                timeout=20,
                allow_4xx_json=True,
            )
        except ProviderError:
            return None
        if not isinstance(payload, dict):
            return None
        metadata = payload.get("ResponseMetadata")
        error = metadata.get("Error") if isinstance(metadata, dict) else None
        if isinstance(error, dict):
            return None
        result = payload.get("Result")
        if not isinstance(result, dict):
            return None

        end_time = _iso_to_datetime(result.get("EndTime"))
        remaining_days: float | None = None
        if end_time is not None:
            now = dt.datetime.now(dt.timezone.utc)
            remaining_days = float(
                max(0, int((end_time - now).total_seconds() // 86400))
            )
        plan_type = result.get("PlanType")
        status = result.get("Status")
        auto_renew = result.get("AutoRenew")
        return PlanInfo(
            plan_type=str(plan_type) if plan_type is not None else None,
            status=str(status) if status is not None else None,
            remaining_days=remaining_days,
            start_time=_iso_to_datetime(result.get("StartTime")),
            end_time=end_time,
            auto_renew=auto_renew if isinstance(auto_renew, bool) else None,
        )

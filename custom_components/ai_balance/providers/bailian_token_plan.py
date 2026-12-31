"""Alibaba Cloud Bailian Token Plan quota usage (unofficial console API).

Token Plan quota has no documented API: the ``sk-sp-`` inference key cannot
read it.  The console web app talks to an undocumented gateway, and the
official ``bl`` CLI calls the same endpoints.  This provider mirrors that:

1. Sign ``GenerateCLIAccessToken`` (ACS3-HMAC-SHA256) with the AccessKey to
   mint a short-lived console token.
2. Call the console gateway (``/cli/api.json``, bearer token) for the usage,
   subscription and add-on summary payloads.

This is an unofficial endpoint and may break when Alibaba changes the
console.  The required RAM permissions are explained in the config flow.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlencode

from ..const import CONF_ACCESS_KEY_ID, CONF_ACCESS_KEY_SECRET, CONF_SITE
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

_LOGGER = logging.getLogger(__name__)

ACS_VERSION = "2026-02-10"
ACS_ACTION = "GenerateCLIAccessToken"
ACS_PATH = "/modelstudio/cli/generateAccessToken"
# Minted console tokens live about 20 minutes; refresh before that.
TOKEN_TTL_SECONDS = 15 * 60

API_USAGE = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/usage"
API_SUBSCRIPTION = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/subscription"
API_ADDON = "zeldaHttp.apikeyMgr./tokenplan/personal/api/v2/addon/summary"

WINDOW_RE = re.compile(
    r"^per(\d+)(Hour|Day|Week|Month)(Percentage|ResetTime|TotalCredits|UsedCredits)$"
)
# unit suffix, Chinese label particle, hours (for deterministic ordering)
_WINDOW_UNITS: dict[str, tuple[str, str, int]] = {
    "Hour": ("h", "小时", 1),
    "Day": ("d", "天", 24),
    "Week": ("w", "周", 168),
    "Month": ("m", "月", 720),
}
_WINDOW_TRANSLATION_KEYS = {
    "5h": "quota_5h",
    "1d": "quota_daily",
    "7d": "quota_weekly",
    "30d": "quota_monthly",
    "1w": "quota_weekly",
    "1m": "quota_monthly",
}

_ACS_AUTH_CODES = frozenset(
    {
        "nopermission",
        "invalidaccesskey",
        "invalidaccesskeyid",
        "invalidaccesskeyid.notfound",
        "invalidaccesskeyid.inactive",
        "accesskeydisabled",
        "signaturedoesnotmatch",
        "forbidden",
        "unauthorized",
        "invalidsecuritytoken",
    }
)
_ACS_AUTH_PREFIXES = ("forbidden.", "invalidaccesskeyid.", "invalidsecuritytoken.")
# Only consulted when the console response carries no usable error code.
_CONSOLE_AUTH_CODE_MARKERS = (
    "notauthorised",
    "notauthorized",
    "nopermission",
    "forbidden",
    "unauthorized",
    "accessdenied",
    "invalidaccesskey",
    "consoleneedlogin",
    "notlogined",
    "notlogin",
    "sessionexpired",
)
_CONSOLE_AUTH_MESSAGE_HINTS = (
    "未授权",
    "无权限",
    "登录已过期",
    "请登录",
    "forbidden",
    "unauthorized",
    "not authorized",
    "not authorised",
    "permission denied",
)
_SESSION_EXPIRED_CODE_MARKERS = (
    "consoleneedlogin",
    "notlogined",
    "notlogin",
    "sessionexpired",
)
_SESSION_EXPIRED_MESSAGE_HINTS = ("session expired", "登录已过期", "登录过期")


@dataclass(frozen=True, slots=True)
class BailianSite:
    """Console gateway + token-minting host for one Token Plan site."""

    region: str
    console_host: str
    console_action: str
    mint_host: str
    addon_commodity: str
    # bailian-cli-core 2.33.0 sends BAILIAN_ALIYUN for every region/site; kept
    # per-site in case Alibaba ever splits the value.
    console_site: str = "BAILIAN_ALIYUN"


SITES: dict[str, BailianSite] = {
    "domestic_cn_beijing": BailianSite(
        region="cn-beijing",
        console_host="bailian-cs.console.aliyun.com",
        console_action="BroadScopeAspnGateway",
        mint_host="modelstudio.cn-beijing.aliyuncs.com",
        addon_commodity="sfm_tokenplansoloaddon_public_cn",
    ),
    "domestic_ap_southeast_1": BailianSite(
        region="ap-southeast-1",
        console_host="modelstudio-cs.console.aliyun.com",
        console_action="IntlBroadScopeAspnGateway",
        mint_host="modelstudio.ap-southeast-1.aliyuncs.com",
        addon_commodity="sfm_tokenplansoloaddon_public_cn",
    ),
    "intl_ap_southeast_1": BailianSite(
        region="ap-southeast-1",
        console_host="bailian-singapore-cs.alibabacloud.com",
        console_action="IntlBroadScopeAspnGateway",
        mint_host="modelstudio.ap-southeast-1.aliyuncs.com",
        addon_commodity="sfm_tokenplansoloaddon_public_intl",
    ),
}
DEFAULT_SITE = "domestic_cn_beijing"


def _is_acs_auth_code(code: str) -> bool:
    """ACS error codes that mean the AccessKey itself was rejected."""

    lowered = code.strip().lower()
    if not lowered:
        return False
    return lowered in _ACS_AUTH_CODES or lowered.startswith(_ACS_AUTH_PREFIXES)


def _is_console_auth(code: str, message: str) -> bool:
    """Whether a console error is a credential problem (prefer the code)."""

    lowered = code.strip().lower()
    if any(marker in lowered for marker in _CONSOLE_AUTH_CODE_MARKERS):
        return True
    if lowered and lowered not in ("unknown", "unexpectedresponse"):
        return False
    message_lower = message.lower()
    return any(hint in message_lower for hint in _CONSOLE_AUTH_MESSAGE_HINTS)


def _is_session_expired(code: str, message: str) -> bool:
    """Whether the console token expired and a re-mint can recover."""

    lowered = code.strip().lower()
    if any(marker in lowered for marker in _SESSION_EXPIRED_CODE_MARKERS):
        return True
    if lowered and lowered not in ("unknown", "unexpectedresponse"):
        return False
    message_lower = message.lower()
    return any(hint in message_lower for hint in _SESSION_EXPIRED_MESSAGE_HINTS)


def build_acs_headers(
    access_key_id: str,
    access_key_secret: str,
    *,
    host: str,
    x_date: str | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """ACS3-HMAC-SHA256 headers for the GenerateCLIAccessToken call."""

    payload_hash = hashlib.sha256(b"").hexdigest()
    headers = {
        "host": host,
        "x-acs-action": ACS_ACTION,
        "x-acs-version": ACS_VERSION,
        "x-acs-date": x_date or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "x-acs-signature-nonce": nonce or secrets.token_hex(16),
        "x-acs-content-sha256": payload_hash,
        "content-type": "application/json",
    }
    keys = sorted(headers)
    canonical_headers = "".join(f"{key}:{headers[key]}\n" for key in keys)
    signed_headers = ";".join(keys)
    canonical_request = "\n".join(
        ["POST", ACS_PATH, "", canonical_headers, signed_headers, payload_hash]
    )
    string_to_sign = (
        "ACS3-HMAC-SHA256\n"
        + hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    )
    signature = hmac.new(
        access_key_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers["authorization"] = (
        f"ACS3-HMAC-SHA256 Credential={access_key_id},"
        f"SignedHeaders={signed_headers},Signature={signature}"
    )
    return headers


def console_error(payload: Any) -> tuple[str, str] | None:
    """Return ``(code, message)`` for a console gateway business error."""

    if not isinstance(payload, dict):
        return ("UnexpectedResponse", "unexpected response")
    data = payload.get("data")
    if not isinstance(data, dict):
        return ("UnexpectedResponse", "response has no data")
    if data.get("success") is False:
        code = str(data.get("errorCode") or data.get("code") or "unknown")
        message = str(data.get("errorMsg") or data.get("message") or "")
        return code, message
    envelope = data.get("DataV2")
    if isinstance(envelope, dict):
        inner = envelope.get("data")
        if isinstance(inner, dict) and inner.get("success") is False:
            return str(inner.get("code") or "unknown"), str(inner.get("msg") or "")
    return None


def _inner_data(payload: Any) -> dict[str, Any] | None:
    """Unwrap the DataV2 envelope down to the innermost data mapping."""

    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    envelope = data.get("DataV2")
    if isinstance(envelope, dict):
        inner = envelope.get("data")
        if isinstance(inner, dict):
            body = inner.get("data")
            if isinstance(body, dict):
                return body
    body = data.get("data")
    return body if isinstance(body, dict) else None


def _window_label(count: int, unit: str) -> str:
    if unit == "Hour":
        return f"{count} 小时使用率"
    if unit == "Day":
        return "日使用率" if count == 1 else f"{count} 天使用率"
    if unit == "Week":
        return "周使用率" if count == 1 else f"{count} 周使用率"
    if unit == "Month":
        return "月使用率" if count == 1 else f"{count} 个月使用率"
    return f"{count} {unit} 使用率"


def _parse_plan(payload: Any) -> PlanInfo | None:
    body = _inner_data(payload)
    if not isinstance(body, dict):
        return None
    auto_renew = body.get("autoRenewFlag")
    return PlanInfo(
        plan_type=str(body["specCode"]) if body.get("specCode") is not None else None,
        status=str(body["status"]) if body.get("status") is not None else None,
        remaining_days=to_float(body.get("remainingDays")),
        start_time=ms_to_datetime(body.get("startTime")),
        end_time=ms_to_datetime(body.get("endTime")),
        auto_renew=auto_renew if isinstance(auto_renew, bool) else None,
        instance_code=str(body["instanceCode"])
        if body.get("instanceCode") is not None
        else None,
    )


def _parse_addon(payload: Any) -> dict[str, Any]:
    body = _inner_data(payload)
    if not isinstance(body, dict):
        return {}
    active = to_float(body.get("activeCount"))
    remaining = to_float(body.get("remainingCredits"))
    total = to_float(body.get("totalCredits"))
    attrs: dict[str, Any] = {}
    if active is not None:
        attrs["addon_active_count"] = int(active)
    if remaining is not None:
        attrs["addon_remaining_credits"] = remaining
    if total is not None:
        attrs["addon_total_credits"] = total
    return attrs


class BailianTokenPlanProvider(BaseProvider):
    key = "bailian_token_plan"
    label = "Bailian Token Plan"
    docs_url = "https://bailian.console.aliyun.com/cn-beijing"
    unofficial = True
    has_monetary_balance = False

    def __init__(self, session, config: Mapping[str, Any]) -> None:
        super().__init__(session, config)
        self._token: str | None = None
        self._token_expires = 0.0
        self._token_lock = asyncio.Lock()

    @classmethod
    def unique_id(cls, config: Mapping[str, Any]) -> str:
        access_key_id = str(config.get(CONF_ACCESS_KEY_ID) or "").strip()
        if not access_key_id:
            raise ProviderAuthError("AccessKey ID is missing")
        site = str(config.get(CONF_SITE) or DEFAULT_SITE)
        return f"bailian-token-plan-{site}-{access_key_id}"

    def _site(self) -> BailianSite:
        site_key = str(self.config.get(CONF_SITE) or DEFAULT_SITE)
        site = SITES.get(site_key)
        if site is None:
            raise ProviderError(f"unknown Bailian site: {site_key}")
        return site

    async def _async_get_token(
        self,
        access_key_id: str,
        secret_access_key: str,
        site: BailianSite,
        *,
        failed_token: str | None = None,
    ) -> str:
        """Return a cached console token, minting one when needed.

        ``failed_token`` is the token that just got rejected.  It only forces a
        refresh while it is still the cached token; if a concurrent caller has
        already replaced it, the fresh token is reused instead of minting again.
        """

        async with self._token_lock:
            now = time.monotonic()
            if (
                self._token
                and now < self._token_expires
                and self._token != failed_token
            ):
                return self._token

            headers = build_acs_headers(
                access_key_id, secret_access_key, host=site.mint_host
            )
            headers.pop("host", None)  # aiohttp sets Host from the URL
            headers["Accept"] = "application/json"
            headers["User-Agent"] = USER_AGENT
            payload = await self._post_json_bytes(
                f"https://{site.mint_host}{ACS_PATH}",
                b"",
                headers=headers,
                timeout=30,
                allow_4xx_json=True,
            )
            token = ""
            if isinstance(payload, dict):
                token = str(payload.get("cliAccessToken") or "").strip()
            if token:
                self._token = token
                self._token_expires = time.monotonic() + TOKEN_TTL_SECONDS
                return token

            code = ""
            message = ""
            if isinstance(payload, dict):
                code = str(payload.get("Code") or payload.get("code") or "")
                message = str(payload.get("Message") or payload.get("message") or "")
            detail = (
                f"{code}: {message}"
                if code and message
                else (code or message or "missing cliAccessToken")
            )
            error_cls = (
                ProviderAuthError if _is_acs_auth_code(code) else ProviderError
            )
            raise error_cls(f"GenerateCLIAccessToken failed: {self.redact(detail)}")

    async def _console_call(
        self,
        api: str,
        token: str,
        site: BailianSite,
        data: Mapping[str, Any] | None = None,
    ) -> Any:
        cornerstone = {
            "protocol": "V2",
            "console": "ONE_CONSOLE",
            "productCode": "p_efm",
            "switchUserType": 3,
            "consoleSite": site.console_site,
        }
        params = json.dumps(
            {"Api": api, "V": "1.0", "Data": {**(data or {}), "cornerstoneParam": cornerstone}},
            separators=(",", ":"),
        )
        query = urlencode(
            {"action": site.console_action, "product": "sfm_bailian", "api": api}
        )
        return await self._post_form(
            f"https://{site.console_host}/cli/api.json?{query}",
            {"params": params, "region": site.region},
            headers={
                "Accept": "*/*",
                "Authorization": f"Bearer {token}",
                "User-Agent": USER_AGENT,
            },
            timeout=30,
            allow_4xx_json=True,
        )

    async def _fetch_payloads(self, token: str, site: BailianSite):
        return await asyncio.gather(
            self._console_call(API_USAGE, token, site),
            self._console_call(API_SUBSCRIPTION, token, site),
            self._console_call(
                API_ADDON, token, site, {"commodityCode": site.addon_commodity}
            ),
        )

    async def async_fetch(self) -> BalanceSnapshot:
        access_key_id = str(self.config.get(CONF_ACCESS_KEY_ID) or "").strip()
        secret_access_key = str(
            self.config.get(CONF_ACCESS_KEY_SECRET) or ""
        ).strip()
        if not access_key_id or not secret_access_key:
            raise ProviderAuthError("AccessKey ID or secret is missing")
        site = self._site()

        token = await self._async_get_token(access_key_id, secret_access_key, site)
        usage_payload, subscription_payload, addon_payload = await self._fetch_payloads(
            token, site
        )

        errors = [
            console_error(payload)
            for payload in (usage_payload, subscription_payload, addon_payload)
        ]
        if any(
            error is not None and _is_session_expired(*error) for error in errors
        ):
            token = await self._async_get_token(
                access_key_id, secret_access_key, site, failed_token=token
            )
            usage_payload, subscription_payload, addon_payload = (
                await self._fetch_payloads(token, site)
            )
            errors = [
                console_error(payload)
                for payload in (usage_payload, subscription_payload, addon_payload)
            ]

        usage_error = errors[0]
        if usage_error:
            code, message = usage_error
            detail = f"{code}: {message}" if message else code
            error_cls = (
                ProviderAuthError
                if _is_console_auth(code, message)
                else ProviderError
            )
            raise error_cls(f"Bailian Token Plan error: {self.redact(detail)}")

        usage = _inner_data(usage_payload)
        if not isinstance(usage, dict):
            raise ProviderError(
                "Bailian Token Plan returned an unexpected usage payload"
            )

        plan: PlanInfo | None = None
        if console_error(subscription_payload) is None:
            plan = _parse_plan(subscription_payload)
        else:
            error = console_error(subscription_payload)
            _LOGGER.debug(
                "Bailian Token Plan subscription metadata unavailable: %s",
                self.redact(str(error)),
            )

        addon_attrs: dict[str, Any] = {}
        if console_error(addon_payload) is None:
            addon_attrs = _parse_addon(addon_payload)
        else:
            error = console_error(addon_payload)
            _LOGGER.debug(
                "Bailian Token Plan add-on summary unavailable: %s",
                self.redact(str(error)),
            )

        extra: dict[str, Any] = {}
        promo_used = to_float(usage.get("promoUsedCredits"))
        promo_total = to_float(usage.get("promoTotalCredits"))
        if promo_used is not None:
            extra["promo_used_credits"] = promo_used
        if promo_total is not None:
            extra["promo_total_credits"] = promo_total
        extra.update(addon_attrs)

        windows: dict[tuple[int, str], dict[str, Any]] = {}
        for key, value in usage.items():
            match = WINDOW_RE.match(str(key))
            if not match:
                continue
            count = int(match.group(1))
            unit = match.group(2)
            kind = match.group(3)
            windows.setdefault((count, unit), {})[kind] = value

        quotas: list[QuotaItem] = []
        for (count, unit), fields in sorted(
            windows.items(),
            key=lambda item: item[0][0] * _WINDOW_UNITS[item[0][1]][2],
        ):
            suffix = _WINDOW_UNITS[unit][0]
            window = f"{count}{suffix}"
            quotas.append(
                QuotaItem(
                    window=window,
                    label=_window_label(count, unit),
                    used=to_float(fields.get("UsedCredits")),
                    quota=to_float(fields.get("TotalCredits")),
                    unit="Credits",
                    reset_time=ms_to_datetime(fields.get("ResetTime")),
                    enabled_default=unit == "Month",
                    translation_key=_WINDOW_TRANSLATION_KEYS.get(window),
                    unique_prefix="credits",
                    extra=dict(extra),
                )
            )
        if not quotas:
            raise ProviderError("Bailian Token Plan returned no quota windows")

        return BalanceSnapshot(
            provider=self.key,
            items=[],
            quotas=quotas,
            plan=plan,
            raw={"plan_type": plan.plan_type if plan else None},
        )

"""Alibaba Cloud BSS account balance (the account backing Bailian)."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import uuid
from typing import Any, Mapping
from urllib.parse import quote, urlencode

from ..const import CONF_ACCESS_KEY_ID, CONF_ACCESS_KEY_SECRET
from .base import (
    BalanceItem,
    BalanceSnapshot,
    BaseProvider,
    ProviderAuthError,
    ProviderError,
    USER_AGENT,
    to_float,
)

BAILIAN_ENDPOINT = "https://business.aliyuncs.com/"
BAILIAN_API_VERSION = "2017-12-14"

_BAILIAN_AUTH_CODES = {
    "InvalidAccessKeyId.NotFound",
    "InvalidAccessKeyId",
    "InvalidAccessKeyId.Inactive",
    "AccessKeyDisabled",
    "SignatureDoesNotMatch",
    "Forbidden",
    "Forbidden.RAM",
    "NotAuthorized",
    "NoPermission",
}


def _is_auth_code(code: object) -> bool:
    """Bailian returns credential failures as business codes, often on HTTP 400/404."""

    normalized = str(code or "").strip()
    if normalized in _BAILIAN_AUTH_CODES:
        return True
    lowered = normalized.lower()
    return any(
        marker in lowered
        for marker in ("accesskey", "signature", "forbidden", "notauthorized", "nopermission")
    )


def _percent_encode(value: object) -> str:
    return quote(str(value), safe="-_.~")


def build_signed_url(
    access_key_id: str,
    access_key_secret: str,
    *,
    timestamp: str | None = None,
    nonce: str | None = None,
) -> str:
    """Build an RPC-style HMAC-SHA1 signed URL for QueryAccountBalance."""

    params = {
        "AccessKeyId": access_key_id,
        "Action": "QueryAccountBalance",
        "Format": "JSON",
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": nonce or str(uuid.uuid4()),
        "SignatureVersion": "1.0",
        "Timestamp": timestamp
        or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "Version": BAILIAN_API_VERSION,
    }
    canonical = "&".join(
        f"{_percent_encode(key)}={_percent_encode(value)}"
        for key, value in sorted(params.items())
    )
    string_to_sign = "GET&%2F&" + _percent_encode(canonical)
    digest = hmac.new(
        (access_key_secret + "&").encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    params["Signature"] = base64.b64encode(digest).decode("ascii")
    return BAILIAN_ENDPOINT + "?" + urlencode(params, quote_via=quote, safe="-_.~")


class BailianProvider(BaseProvider):
    key = "bailian"
    label = "Bailian / Alibaba Cloud"
    docs_url = "https://bailian.console.aliyun.com"

    @classmethod
    def unique_id(cls, config: Mapping[str, Any]) -> str:
        access_key_id = str(config.get(CONF_ACCESS_KEY_ID) or "").strip()
        if not access_key_id:
            raise ProviderAuthError("AccessKey ID is missing")
        return f"ak-{access_key_id}"

    async def async_fetch(self) -> BalanceSnapshot:
        access_key_id = str(self.config.get(CONF_ACCESS_KEY_ID) or "").strip()
        access_key_secret = str(self.config.get(CONF_ACCESS_KEY_SECRET) or "").strip()
        if not access_key_id or not access_key_secret:
            raise ProviderAuthError("AccessKey ID or secret is missing")

        payload = await self._get_json(
            build_signed_url(access_key_id, access_key_secret),
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            timeout=30,
            allow_4xx_json=True,
        )
        if not isinstance(payload, dict):
            raise ProviderError("BSS returned an unexpected payload")
        if not payload.get("Success"):
            code = payload.get("Code")
            message = payload.get("Message") or "unknown error"
            error_cls = ProviderAuthError if _is_auth_code(code) else ProviderError
            raise error_cls(f"BSS error {code}: {self.redact(str(message))}")

        data = payload.get("Data")
        if not isinstance(data, dict):
            raise ProviderError("BSS response is missing Data")
        currency = str(data.get("Currency") or "CNY").strip().upper()

        item = BalanceItem(
            currency=currency,
            available=to_float(data.get("AvailableAmount")),
            cash=to_float(data.get("AvailableCashAmount")),
            credit=to_float(data.get("CreditAmount")),
            extra={
                "mybank_credit": to_float(data.get("MybankCreditAmount")),
                "quota_limit": to_float(data.get("QuotaLimit")),
            },
        )
        return BalanceSnapshot(
            provider=self.key,
            items=[item],
            available_flag=True,
            raw={"request_id": payload.get("RequestId")},
        )

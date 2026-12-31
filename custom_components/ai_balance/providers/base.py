"""Shared provider plumbing for the AI Balance integration.

Every provider is an isolated HTTP client. It turns a provider-specific JSON
payload into a normalised :class:`BalanceSnapshot`; nothing else in the
integration needs to know about the provider's wire format.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import quote, quote_plus, urlencode

import aiohttp

from ..const import SECRET_KEYS, VERSION

USER_AGENT = f"ha-ai-balance/{VERSION} (+https://github.com/Square-N/ha-ai-balance)"

_AUTH_HINTS = (
    "unauthorized",
    "unauthenticated",
    "invalid token",
    "invalid api key",
    "token is invalid",
    "api key is invalid",
    "authentication",
    "not authorized",
    "permission denied",
    "access denied",
    "forbidden",
    "invalid access key",
    "not allowed",
    "无效的token",
    "无效的 token",
    "token无效",
    "token 无效",
    "token已过期",
    "token 已过期",
    "令牌无效",
    "令牌已过期",
    "未登录",
    "无权",
    "认证失败",
    "鉴权失败",
    "身份验证失败",
    "密钥无效",
    "密钥不存在",
    "401",
    "403",
)


class ProviderError(Exception):
    """A provider request failed for a non-credential reason."""


class ProviderAuthError(ProviderError):
    """The provider rejected the stored credential."""


def looks_like_auth_error(message: str) -> bool:
    """Best-effort classification for providers that return HTTP 200 errors."""

    lowered = message.lower()
    return any(hint in lowered for hint in _AUTH_HINTS)


def to_float(value: Any) -> float | None:
    """Parse provider money fields, which are sometimes strings."""

    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def hash_secret(value: str) -> str:
    """Stable, non-reversible id used as the config entry unique id."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def ms_to_datetime(value: Any) -> datetime | None:
    """Convert epoch milliseconds to an aware UTC datetime."""

    number = to_float(value)
    if number is None or number <= 0:
        return None
    try:
        return datetime.fromtimestamp(number / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


@dataclass(slots=True)
class BalanceItem:
    """One currency's balance for one provider."""

    currency: str
    available: float | None = None
    cash: float | None = None
    voucher: float | None = None
    gift: float | None = None
    credit: float | None = None
    frozen: float | None = None
    total_spent: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_attributes(self) -> dict[str, Any]:
        """Return the non-primary fields as sensor attributes."""

        attrs: dict[str, Any] = {}
        for key in ("cash", "voucher", "gift", "credit", "frozen", "total_spent"):
            value = getattr(self, key)
            if value is not None:
                attrs[key] = value
        attrs.update(self.extra)
        return attrs


@dataclass(slots=True)
class PlanInfo:
    """Subscription metadata for quota-based plans (optional)."""

    plan_type: str | None = None
    status: str | None = None
    remaining_days: float | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    auto_renew: bool | None = None
    instance_code: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BalanceSnapshot:
    """A provider's full answer, normalised across providers."""

    provider: str
    items: list[BalanceItem]
    available_flag: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    quotas: list["QuotaItem"] = field(default_factory=list)
    plan: PlanInfo | None = None


@dataclass(slots=True)
class QuotaItem:
    """One rolling-window quota (e.g. Agent Plan AFP windows).

    Quotas are usage percentages, not money, so they are kept apart from
    :class:`BalanceItem` and rendered by a dedicated percentage sensor.
    """

    window: str
    label: str
    used: float | None = None
    quota: float | None = None
    unit: str = "AFP"
    reset_time: datetime | None = None
    subscribe_time: datetime | None = None
    enabled_default: bool = True
    # Entity translation key (quota_5h, quota_monthly, ...); when unset the
    # sensor falls back to ``label`` as a static name.
    translation_key: str | None = None
    # Prefix of the entity registry unique id. Must stay "afp" for the
    # Volcengine Agent Plan entries so existing registry rows keep matching.
    unique_prefix: str = "afp"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def entity_key(self) -> tuple[str, str]:
        """Identity of this quota sensor within one config entry."""

        return (self.unique_prefix, self.window)

    @property
    def remaining(self) -> float | None:
        if self.used is None or self.quota is None:
            return None
        return self.quota - self.used

    @property
    def usage_percent(self) -> float | None:
        """Used / quota * 100; None when the provider gives no usable quota."""

        if self.used is None or self.quota is None or self.quota <= 0:
            return None
        return self.used / self.quota * 100


class BaseProvider:
    """Base class for one provider client.

    Subclasses set ``key``/``label``/``docs_url`` and implement
    :meth:`async_fetch`. They should never expose the credential they were
    constructed with.
    """

    key: str = ""
    label: str = ""
    docs_url: str = ""
    unofficial: bool = False
    has_monetary_balance: bool = True

    def __init__(self, session: aiohttp.ClientSession, config: Mapping[str, Any]) -> None:
        self._session = session
        self.config = dict(config)
        secrets: set[str] = set()
        for key in SECRET_KEYS:
            value = config.get(key)
            if not isinstance(value, str):
                continue
            value = value.strip()
            if len(value) < 4:
                continue
            secrets.add(value)
            secrets.add(quote(value, safe=""))
            secrets.add(quote_plus(value))
        self._secrets = tuple(sorted(secrets, key=len, reverse=True))

    # -- identity -----------------------------------------------------

    @classmethod
    def unique_id(cls, config: Mapping[str, Any]) -> str:
        """Return a stable, non-secret identity for this account."""

        api_key = str(config.get("api_key") or "").strip()
        if not api_key:
            raise ProviderAuthError("API key is missing")
        return hash_secret(api_key)

    # -- helpers ------------------------------------------------------

    def redact(self, text: str) -> str:
        result = text
        for secret in self._secrets:
            result = result.replace(secret, "<REDACTED>")
        return result

    async def _get_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 25,
        allow_4xx_json: bool = False,
    ) -> Any:
        """GET a JSON document, mapping failures to provider errors."""

        try:
            async with self._session.get(
                url,
                headers=dict(headers or {}),
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                body = await response.text()
                if response.status == 401 or (
                    response.status == 403 and not allow_4xx_json
                ):
                    raise ProviderAuthError(
                        f"HTTP {response.status}: {self.redact(body[:300])}"
                    )
                if 300 <= response.status < 400:
                    raise ProviderError(f"unexpected redirect HTTP {response.status}")
                if allow_4xx_json and 400 <= response.status < 500:
                    try:
                        payload = json.loads(body)
                    except json.JSONDecodeError as err:
                        raise ProviderError(
                            f"HTTP {response.status}: {self.redact(body[:300])}"
                        ) from err
                    if isinstance(payload, dict):
                        return payload
                    raise ProviderError(
                        f"HTTP {response.status}: {self.redact(body[:300])}"
                    )
                if response.status >= 400:
                    raise ProviderError(
                        f"HTTP {response.status}: {self.redact(body[:300])}"
                    )
                try:
                    return json.loads(body)
                except json.JSONDecodeError as err:
                    raise ProviderError(
                        "provider returned non-JSON: "
                        f"{self.redact(body[:160])}"
                    ) from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ProviderError(
                f"request failed: {type(err).__name__}: {self.redact(str(err))}"
            ) from err

    async def _post_json(
        self,
        url: str,
        payload: Mapping[str, Any],
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 25,
        allow_4xx_json: bool = False,
    ) -> Any:
        """POST a JSON body and decode the JSON response."""

        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return await self._post_json_bytes(
            url,
            body,
            headers=headers,
            timeout=timeout,
            allow_4xx_json=allow_4xx_json,
        )

    async def _post_json_bytes(
        self,
        url: str,
        body: bytes,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 25,
        allow_4xx_json: bool = False,
    ) -> Any:
        """POST an already-serialised body (so a signature matches the bytes)."""

        try:
            async with self._session.post(
                url,
                data=body,
                headers=dict(headers or {}),
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                text = await response.text()
                if response.status == 401 or (
                    response.status == 403 and not allow_4xx_json
                ):
                    raise ProviderAuthError(
                        f"HTTP {response.status}: {self.redact(text[:300])}"
                    )
                if 300 <= response.status < 400:
                    raise ProviderError(f"unexpected redirect HTTP {response.status}")
                if allow_4xx_json and 400 <= response.status < 500:
                    try:
                        decoded = json.loads(text)
                    except json.JSONDecodeError as err:
                        raise ProviderError(
                            f"HTTP {response.status}: {self.redact(text[:300])}"
                        ) from err
                    if isinstance(decoded, dict):
                        return decoded
                    raise ProviderError(
                        f"HTTP {response.status}: {self.redact(text[:300])}"
                    )
                if response.status >= 400:
                    raise ProviderError(
                        f"HTTP {response.status}: {self.redact(text[:300])}"
                    )
                try:
                    return json.loads(text)
                except json.JSONDecodeError as err:
                    raise ProviderError(
                        "provider returned non-JSON: "
                        f"{self.redact(text[:160])}"
                    ) from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ProviderError(
                f"request failed: {type(err).__name__}: {self.redact(str(err))}"
            ) from err

    async def _post_form(
        self,
        url: str,
        form: Mapping[str, Any],
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 25,
        allow_4xx_json: bool = False,
    ) -> Any:
        """POST a url-encoded form body and decode the JSON response."""

        body = urlencode({key: str(value) for key, value in form.items()}).encode("utf-8")
        merged = {"Content-Type": "application/x-www-form-urlencoded"}
        merged.update(headers or {})
        return await self._post_json_bytes(
            url,
            body,
            headers=merged,
            timeout=timeout,
            allow_4xx_json=allow_4xx_json,
        )

    async def async_fetch(self) -> BalanceSnapshot:
        raise NotImplementedError

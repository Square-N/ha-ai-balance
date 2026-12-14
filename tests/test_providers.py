"""Offline provider tests.

Run with: python3 tests/test_providers.py

The integration itself is not imported by Home Assistant here, so this file
installs lightweight stubs for the `homeassistant` package before importing
the provider modules.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_HA_MODULES = (
    "homeassistant",
    "homeassistant.config_entries",
    "homeassistant.const",
    "homeassistant.core",
    "homeassistant.exceptions",
    "homeassistant.helpers",
    "homeassistant.helpers.aiohttp_client",
    "homeassistant.helpers.update_coordinator",
    "homeassistant.util",
    "homeassistant.util.dt",
)


def _install_ha_stubs() -> None:
    for name in _HA_MODULES:
        if name in sys.modules:
            continue
        module = types.ModuleType(name)
        module.__path__ = []  # type: ignore[attr-defined]
        module.__getattr__ = lambda attr: MagicMock()  # noqa: B010
        sys.modules[name] = module


_install_ha_stubs()

from custom_components.ai_balance.providers import get_provider_class  # noqa: E402
from custom_components.ai_balance.providers.bailian import build_signed_url  # noqa: E402
from custom_components.ai_balance.providers.base import (  # noqa: E402
    ProviderAuthError,
    ProviderError,
    to_float,
)


class FakeResponse:
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self._body = body

    async def text(self) -> str:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    def __init__(self, responses) -> None:
        self.responses = responses
        self.calls: list[dict] = []

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append(
            {
                "url": url,
                "headers": headers or {},
                "timeout": timeout,
                "allow_redirects": kwargs.get("allow_redirects"),
            }
        )
        item = self.responses.pop(0) if isinstance(self.responses, list) else self.responses
        if isinstance(item, Exception):
            raise item
        status, payload = item
        body = payload if isinstance(payload, str) else json.dumps(payload)
        return FakeResponse(status, body)


async def _fetch(key: str, config: dict, response):
    provider = get_provider_class(key)(FakeSession(response), config)
    return await provider.async_fetch()


def _balance(snapshot, currency="CNY"):
    return next(item for item in snapshot.items if item.currency == currency)


def test_vapi():
    snapshot = asyncio.run(
        _fetch(
            "vapi",
            {"access_token": "tok-abcdef", "user_id": "12345", "quota_per_usd": 500_000},
            (200, {"success": True, "data": {"quota": 1_000_000, "used_quota": 500_000, "request_count": 42}}),
        )
    )
    item = _balance(snapshot, "USD")
    assert item.available == 2.0
    assert item.total_spent == 1.0
    assert item.extra["request_count"] == 42


def test_vapi_requires_user_id():
    for config in ({"access_token": "tok-abcdef"}, {"access_token": "tok-abcdef", "user_id": " "}):
        try:
            asyncio.run(_fetch("vapi", config, (200, {"success": True, "data": {"quota": 1}})))
        except ProviderAuthError as err:
            assert "user id" in str(err).lower()
        else:
            raise AssertionError("V-API must reject an empty user id")


def test_deepseek_multicurrency():
    snapshot = asyncio.run(
        _fetch(
            "deepseek",
            {"api_key": "sk-deepseek"},
            (
                200,
                {
                    "is_available": True,
                    "balance_infos": [
                        {"currency": "CNY", "total_balance": "12.50", "granted_balance": "2.50", "topped_up_balance": "10.00"},
                        {"currency": "USD", "total_balance": "1.25", "granted_balance": "0.25", "topped_up_balance": "1.00"},
                    ],
                },
            ),
        )
    )
    assert snapshot.available_flag is True
    assert [i.currency for i in snapshot.items] == ["CNY", "USD"]
    cny = _balance(snapshot)
    assert cny.available == 12.5 and cny.gift == 2.5 and cny.cash == 10.0


def test_mimo():
    snapshot = asyncio.run(
        _fetch(
            "mimo",
            {"api_key": "mimo-key"},
            (
                200,
                {
                    "object": "balance",
                    "is_available": True,
                    "balance_infos": [
                        {
                            "currency": "CNY",
                            "total_available": "8.00",
                            "cash_balance": "5.00",
                            "gift_balance": "3.00",
                            "frozen_balance": "0.00",
                            "credit_limit": "100.00",
                            "credit_available": "100.00",
                        }
                    ],
                },
            ),
        )
    )
    item = _balance(snapshot)
    assert item.available == 8.0 and item.cash == 5.0 and item.gift == 3.0
    assert item.credit == 100.0 and item.extra["credit_available"] == 100.0


def test_bailian_signature_is_stable():
    fixed = {"timestamp": "2026-12-12T04:00:00Z", "nonce": "fixed-nonce"}
    url = build_signed_url("AKIDEXAMPLE", "secret-example", **fixed)
    query = parse_qs(urlsplit(url).query)
    assert query["Action"] == ["QueryAccountBalance"]
    assert query["Timestamp"] == ["2026-12-12T04:00:00Z"]
    assert query["Signature"] == ["cuSjAgJlRDI2P0G7VZgRMa+Fd2c="]


def test_bailian_parse():
    snapshot = asyncio.run(
        _fetch(
            "bailian",
            {"access_key_id": "AKID", "access_key_secret": "secret-example"},
            (
                200,
                {
                    "Success": True,
                    "RequestId": "req-1",
                    "Data": {
                        "Currency": "CNY",
                        "AvailableAmount": "120.00",
                        "AvailableCashAmount": "100.00",
                        "CreditAmount": "20.00",
                        "MybankCreditAmount": "0.00",
                        "QuotaLimit": "0.00",
                    },
                },
            ),
        )
    )
    item = _balance(snapshot)
    assert item.available == 120.0 and item.cash == 100.0 and item.credit == 20.0
    assert item.extra.get("request_id") is None
    assert snapshot.raw["request_id"] == "req-1"


def test_glm_and_kimi():
    glm = asyncio.run(
        _fetch(
            "glm",
            {"api_key": "glm-key"},
            (
                200,
                {
                    "code": 200,
                    "success": True,
                    "data": {
                        "availableBalance": "88.8",
                        "balance": "80.0",
                        "giveAmount": "8.8",
                        "totalSpendAmount": "42.0",
                        "frozenBalance": "0.0",
                        "creditBalance": "0.0",
                        "creditStatus": "NONE",
                    },
                },
            ),
        )
    )
    item = _balance(glm)
    assert item.available == 88.8 and item.total_spent == 42.0 and item.gift == 8.8

    kimi = asyncio.run(
        _fetch(
            "kimi",
            {"api_key": "kimi-key"},
            (
                200,
                {
                    "code": 0,
                    "status": True,
                    "data": {"available_balance": "66.6", "voucher_balance": "6.6", "cash_balance": "60.0"},
                },
            ),
        )
    )
    item = _balance(kimi)
    assert item.available == 66.6 and item.voucher == 6.6 and item.cash == 60.0


def test_auth_and_redaction():
    secret = "sk-super-secret-key"
    try:
        asyncio.run(
            _fetch("deepseek", {"api_key": secret}, (401, {"error": f"invalid key {secret}"}))
        )
    except ProviderAuthError as err:
        assert secret not in str(err)
    else:
        raise AssertionError("401 should raise ProviderAuthError")

    try:
        asyncio.run(_fetch("kimi", {"api_key": "kimi-key"}, (200, "<html>not json</html>")))
    except ProviderError as err:
        assert "non-JSON" in str(err)
    else:
        raise AssertionError("non-JSON should raise ProviderError")


def test_redaction_strips_whitespace_and_keeps_non_secrets():
    secret = "sk-whitespace-secret"
    try:
        asyncio.run(
            _fetch(
                "deepseek",
                {"api_key": f"  {secret}  "},
                (400, {"error": f"deepseek rejected {secret}"}),
            )
        )
    except ProviderError as err:
        message = str(err)
        assert secret not in message
        assert "deepseek" in message
        assert "<REDACTED>" in message
    else:
        raise AssertionError("400 should raise ProviderError")


def test_chinese_auth_hints_trigger_auth_error():
    cases = (
        ("vapi", {"access_token": "tok-abcdef", "user_id": "12345"}, {"success": False, "message": "无效的 token"}),
        ("glm", {"api_key": "glm-key"}, {"code": 200, "success": False, "msg": "认证失败"}),
        ("kimi", {"api_key": "kimi-key"}, {"code": 0, "status": False, "message": "令牌无效"}),
    )
    for key, config, body in cases:
        try:
            asyncio.run(_fetch(key, config, (200, body)))
        except ProviderAuthError:
            pass
        else:
            raise AssertionError(f"{key} should classify a Chinese auth error as auth")


def test_business_error_redacts_token():
    secret = "tok-business-secret"
    try:
        asyncio.run(
            _fetch(
                "vapi",
                {"access_token": secret, "user_id": "12345"},
                (200, {"success": False, "message": f"invalid token {secret}"}),
            )
        )
    except ProviderAuthError as err:
        assert secret not in str(err)
        assert "<REDACTED>" in str(err)
    else:
        raise AssertionError("V-API business auth error should raise ProviderAuthError")


def test_bailian_http_400_404_auth_errors():
    cases = (
        (404, {"Code": "InvalidAccessKeyId.NotFound", "Message": "bad key", "RequestId": "r1"}),
        (400, {"Code": "SignatureDoesNotMatch", "Message": "bad signature", "RequestId": "r2"}),
        (400, {"Code": "Forbidden.RAM", "Message": "no permission", "RequestId": "r3"}),
    )
    for status, body in cases:
        try:
            asyncio.run(
                _fetch(
                    "bailian",
                    {"access_key_id": "AKID", "access_key_secret": "secret-example"},
                    (status, body),
                )
            )
        except ProviderAuthError as err:
            assert body["Code"] in str(err)
        else:
            raise AssertionError(f"Bailian {body['Code']} should raise ProviderAuthError")

    try:
        asyncio.run(
            _fetch(
                "bailian",
                {"access_key_id": "AKID", "access_key_secret": "secret-example"},
                (400, {"Code": "InvalidParameter", "Message": "bad parameter"}),
            )
        )
    except ProviderAuthError:
        raise AssertionError("non-auth Bailian 400 must not be treated as auth")
    except ProviderError:
        pass


def test_vapi_used_quota_missing_is_none():
    snapshot = asyncio.run(
        _fetch(
            "vapi",
            {"access_token": "tok-abcdef", "user_id": "12345", "quota_per_usd": 500_000},
            (200, {"success": True, "data": {"quota": 500_000}}),
        )
    )
    item = _balance(snapshot, "USD")
    assert item.available == 1.0
    assert item.total_spent is None
    assert "used_quota" not in item.extra


def test_to_float_edge_cases():
    assert to_float(0) == 0.0
    assert to_float("0") == 0.0
    assert to_float("-1.5") == -1.5
    assert to_float("1.5") == 1.5
    for value in ("", None, True, False, "NaN", "inf", "not-a-number"):
        assert to_float(value) is None, value


def test_redirect_is_rejected():
    try:
        asyncio.run(_fetch("deepseek", {"api_key": "sk-deepseek"}, (302, "")))
    except ProviderError as err:
        assert "redirect" in str(err).lower()
    else:
        raise AssertionError("3xx must not be followed")


def test_empty_balances_are_errors():
    for key, body in (
        ("deepseek", {"is_available": False, "balance_infos": []}),
        ("mimo", {"object": "balance", "balance_infos": []}),
    ):
        try:
            asyncio.run(_fetch(key, {"api_key": "key-value"}, (200, body)))
        except ProviderError:
            pass
        else:
            raise AssertionError(f"{key} empty balances should fail")


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except Exception as err:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {type(err).__name__}: {err}")
    raise SystemExit(1 if failures else 0)

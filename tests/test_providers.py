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
from custom_components.ai_balance.providers.volc_ark_plan import (  # noqa: E402
    build_signed_headers,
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

    def post(self, url, data=None, headers=None, timeout=None, **kwargs):
        self.calls.append(
            {
                "url": url,
                "data": data,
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


def test_volc_ark_signature_matches_official_vector():
    headers = build_signed_headers(
        # 官方文档示例凭据，拆分写法避免被 secret scanning 误报
        "AKLT" + "YWViMTVmZGYzM2E0NDI5Mzk2MDZjNjFmMjc2MjRjMzg",
        "WkRZeE1EQmxPVGhsWWpWak5HVmtNbUUxTXpZeU9UVXlOMlE1TmpZeVlqTQ==",
        action="ListBill",
        body=b'{"Limit":10,"BillPeriod":"2023-08"}',
        version="2022-01-01",
        host="billing.volcengineapi.com",
        service="billing",
        x_date="20250329T180937Z",
        signed_headers="host;x-date",
    )
    assert headers["Authorization"].endswith(
        "Signature=5e8480ceea12d0000a23c054151c50dd02c1a7dec835004057d19f13d53a7658"
    )


def test_volc_ark_plan_parse():
    payload = {
        "ResponseMetadata": {"RequestId": "req-1", "Action": "GetAFPUsage"},
        "Result": {
            "PlanType": "Medium",
            "AFPFiveHour": {
                "Quota": "10000.0",
                "Used": "209.3",
                "SubscribeTime": 1766380000000,
                "ResetTime": 1766398000000,
            },
            "AFPDaily": {
                "Quota": "50000.0",
                "Used": "0.0",
                "SubscribeTime": 1766300000000,
                "ResetTime": 1766386400000,
            },
            "AFPWeekly": {
                "Quota": "35000.0",
                "Used": "581.7",
                "SubscribeTime": 1766000000000,
                "ResetTime": 1766604800000,
            },
            "AFPMonthly": {
                "Quota": "100000.0",
                "Used": "39243.1",
                "SubscribeTime": 1765000000000,
                "ResetTime": 1767600000000,
            },
        },
    }
    snapshot = asyncio.run(
        _fetch(
            "volc_ark_plan",
            {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
            (200, payload),
        )
    )
    assert snapshot.items == []
    assert snapshot.raw["plan_type"] == "Medium"
    quotas = {quota.window: quota for quota in snapshot.quotas}
    assert set(quotas) == {"5h", "1d", "7d", "30d"}
    assert quotas["5h"].used == 209.3 and quotas["5h"].quota == 10000.0
    assert abs(quotas["5h"].usage_percent - 2.093) < 0.01
    assert abs(quotas["5h"].remaining - 9790.7) < 0.01
    assert quotas["1d"].enabled_default is False
    assert quotas["5h"].enabled_default is True
    assert quotas["30d"].usage_percent > 39
    assert quotas["5h"].reset_time is not None
    assert quotas["5h"].reset_time.tzinfo is not None


def test_volc_ark_plan_zero_quota_and_auth():
    zero_payload = {
        "Result": {
            "PlanType": "Small",
            "AFPDaily": {"Quota": "0", "Used": "0", "ResetTime": 0},
        }
    }
    snapshot = asyncio.run(
        _fetch(
            "volc_ark_plan",
            {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
            (200, zero_payload),
        )
    )
    assert snapshot.quotas[0].usage_percent is None
    assert snapshot.quotas[0].reset_time is None

    try:
        asyncio.run(
            _fetch(
                "volc_ark_plan",
                {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
                (
                    401,
                    {
                        "ResponseMetadata": {
                            "Error": {
                                "Code": "SignatureDoesNotMatch",
                                "Message": "bad signature",
                            }
                        }
                    },
                ),
            )
        )
    except ProviderAuthError:
        pass
    else:
        raise AssertionError("401 SignatureDoesNotMatch should raise ProviderAuthError")

    try:
        asyncio.run(
            _fetch(
                "volc_ark_plan",
                {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
                (400, {"ResponseMetadata": {"Error": {"Code": "InvalidParameter", "Message": "bad"}}}),
            )
        )
    except ProviderAuthError:
        raise AssertionError("non-auth 400 must not be treated as auth")
    except ProviderError:
        pass


def test_volc_ark_plan_registry():
    cls = get_provider_class("volc_ark_plan")
    assert "Agent Plan" in cls.label
    assert cls.has_monetary_balance is False


def test_volc_ark_plan_default_headers_and_metadata_edges():
    body = {
        "ResponseMetadata": None,
        "Result": {
            "PlanType": "Small",
            "AFPMonthly": {"Quota": "1000", "Used": "100", "ResetTime": 1767600000000},
        },
    }
    session = FakeSession((200, body))
    provider = get_provider_class("volc_ark_plan")(
        session,
        {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.quotas[0].usage_percent == 10.0
    headers = session.calls[0]["headers"]
    assert "SignedHeaders=host;x-content-sha256;x-date" in headers["Authorization"]
    assert headers["X-Content-Sha256"] == __import__("hashlib").sha256(b"{}").hexdigest()
    assert session.calls[0]["data"] == b"{}"

    for payload in (
        {"ResponseMetadata": None},
        {"ResponseMetadata": {}, "Result": {"PlanType": "Small"}},
    ):
        try:
            asyncio.run(
                _fetch(
                    "volc_ark_plan",
                    {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
                    (200, payload),
                )
            )
        except ProviderError:
            pass
        else:
            raise AssertionError("missing Result / quota windows should raise ProviderError")


def test_volc_ark_plan_403_and_redaction():
    for status, code, expected in (
        (403, "AccessDenied", ProviderAuthError),
        (403, "InvalidParameter", ProviderError),
        (400, "AccessDenied", ProviderAuthError),
    ):
        body = {"ResponseMetadata": {"Error": {"Code": code, "Message": "denied"}}}
        try:
            asyncio.run(
                _fetch(
                    "volc_ark_plan",
                    {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
                    (status, body),
                )
            )
        except expected:
            pass
        else:
            raise AssertionError(f"HTTP {status} {code} should raise {expected.__name__}")

    secret_id = "AKLT-very-secret-id"
    secret_key = "super-secret-key-value"
    try:
        asyncio.run(
            _fetch(
                "volc_ark_plan",
                {"access_key_id": secret_id, "access_key_secret": secret_key},
                (
                    400,
                    {
                        "ResponseMetadata": {
                            "Error": {
                                "Code": "InvalidParameter",
                                "Message": f"bad {secret_id} / {secret_key}",
                            }
                        }
                    },
                ),
            )
        )
    except ProviderError as err:
        assert secret_id not in str(err) and secret_key not in str(err)
        assert "<REDACTED>" in str(err)
    else:
        raise AssertionError("error should be raised")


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

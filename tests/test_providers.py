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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, unquote, urlsplit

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
from custom_components.ai_balance.providers.bailian_token_plan import (  # noqa: E402
    build_acs_headers,
)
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


# ---------------- Bailian Token Plan (unofficial console API) ----------------


class RouteSession(FakeSession):
    """Fake request-router: matches (needle, response) against the URL."""

    def __init__(self, routes) -> None:
        super().__init__([])
        self.routes = routes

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
        decoded = __import__("urllib.parse", fromlist=["unquote"]).unquote(url)
        for needle, response in self.routes:
            if needle not in decoded:
                continue
            if isinstance(response, list):
                item = response.pop(0) if len(response) > 1 else response[0]
            else:
                item = response
            if isinstance(item, Exception):
                raise item
            status, payload = item
            body = payload if isinstance(payload, str) else json.dumps(payload)
            return FakeResponse(status, body)
        raise AssertionError(f"unexpected POST url: {url}")


def _console_ok(data: dict) -> dict:
    return {
        "code": "200",
        "data": {
            "DataV2": {
                "ret": ["SUCCESS::接口调用成功"],
                "data": {
                    "msg": "Success.",
                    "code": "SUCCESS",
                    "requestId": "req-1",
                    "success": True,
                    "data": data,
                },
            },
            "success": True,
            "httpStatus": 200,
            "errorCode": "",
            "api": "test",
            "errorMsg": "",
        },
        "httpStatusCode": "200",
        "requestId": "req-1",
        "successResponse": True,
    }


def _console_err(code_name: str) -> dict:
    return {
        "code": "200",
        "data": {
            "success": False,
            "errorCode": code_name,
            "errorMsg": "denied",
        },
        "httpStatusCode": "200",
        "requestId": "req-1",
        "successResponse": True,
    }


def _btp_routes(usage, subscription=None, addon=None, mint=(200, {"cliAccessToken": "tok-1"})):
    status, body = mint
    return [
        ("generateAccessToken", (status, body)),
        ("/v2/usage", (200, usage)),
        (
            "/v2/subscription",
            (200, subscription if subscription is not None else _console_ok({"specCode": "lite"})),
        ),
        (
            "/v2/addon/summary",
            (200, addon if addon is not None else _console_ok({"activeCount": 0, "remainingCredits": 0.0, "totalCredits": 0.0})),
        ),
    ]


def test_bailian_token_plan_acs_headers():
    headers = build_acs_headers(
        "AKID",
        "secret-example",
        host="modelstudio.cn-beijing.aliyuncs.com",
        x_date="2026-12-31T00:00:00Z",
        nonce="fixed-nonce",
    )
    assert headers["x-acs-action"] == "GenerateCLIAccessToken"
    assert headers["x-acs-version"] == "2026-02-10"
    assert headers["host"] == "modelstudio.cn-beijing.aliyuncs.com"
    assert headers["authorization"].startswith(
        "ACS3-HMAC-SHA256 Credential=AKID,SignedHeaders="
    )
    assert "x-acs-signature-nonce" in headers["authorization"]
    assert headers["x-acs-signature-nonce"] == "fixed-nonce"


def test_bailian_token_plan_parse():
    usage = _console_ok(
        {
            "per1MonthPercentage": 0.0023812918,
            "promoUsedCredits": 1.0,
            "promoTotalCredits": 10.0,
            "per1MonthUsedCredits": 47.625836,
            "per1MonthTotalCredits": 20000.0,
            "per1MonthResetTime": 1801411200000,
        }
    )
    subscription = _console_ok(
        {
            "instanceCode": "sfm_tokenplansolo_public_cn-6h6543jrk1n",
            "specCode": "lite",
            "remainingDays": 31,
            "startTime": 1798722148000,
            "endTime": 1801411200000,
            "autoRenewFlag": False,
            "status": "VALID",
        }
    )
    addon = _console_ok(
        {"remainingCredits": 0.0, "activeCount": 0, "totalCredits": 0.0}
    )
    session = RouteSession(_btp_routes(usage, subscription, addon))
    provider = get_provider_class("bailian_token_plan")(
        session,
        {
            "access_key_id": "AKID",
            "access_key_secret": "secret-example",
            "site": "domestic_cn_beijing",
        },
    )
    snapshot = asyncio.run(provider.async_fetch())

    assert snapshot.items == []
    assert snapshot.raw["plan_type"] == "lite"
    quota = snapshot.quotas[0]
    assert quota.window == "1m"
    assert quota.label == "月使用率"
    assert quota.unit == "Credits"
    assert quota.used == 47.625836 and quota.quota == 20000.0
    assert abs(quota.usage_percent - 0.23812918) < 1e-6
    assert quota.translation_key == "quota_monthly"
    assert quota.enabled_default is True
    assert quota.unique_prefix == "credits"
    assert quota.reset_time is not None and quota.reset_time.tzinfo is not None
    assert quota.extra["promo_used_credits"] == 1.0
    assert quota.extra["promo_total_credits"] == 10.0
    assert quota.extra["addon_active_count"] == 0
    assert quota.extra["addon_total_credits"] == 0.0

    plan = snapshot.plan
    assert plan is not None
    assert plan.plan_type == "lite" and plan.status == "VALID"
    assert plan.remaining_days == 31.0
    assert plan.auto_renew is False
    assert plan.instance_code == "sfm_tokenplansolo_public_cn-6h6543jrk1n"
    assert plan.start_time and plan.end_time

    assert len(session.calls) == 4
    mint = session.calls[0]
    assert "modelstudio.cn-beijing.aliyuncs.com/modelstudio/cli/generateAccessToken" in mint["url"]
    assert mint["headers"]["authorization"].startswith("ACS3-HMAC-SHA256 Credential=AKID,")
    assert "host" not in {key.lower() for key in mint["headers"]}
    console = session.calls[1]
    assert "bailian-cs.console.aliyun.com/cli/api.json" in console["url"]
    assert "action=BroadScopeAspnGateway" in console["url"]
    assert console["headers"]["Authorization"] == "Bearer tok-1"
    assert b"region=cn-beijing" in console["data"]


def test_bailian_token_plan_windows_defaults():
    usage = _console_ok(
        {
            "per5HourPercentage": 0.05,
            "per5HourUsedCredits": 35.0,
            "per5HourTotalCredits": 700.0,
            "per5HourResetTime": 1801411200000,
            "per1WeekPercentage": 0.01,
            "per1WeekUsedCredits": 10.0,
            "per1WeekTotalCredits": 1000.0,
            "per1WeekResetTime": 1801411200000,
            "per1MonthPercentage": 0.001,
            "per1MonthUsedCredits": 20.0,
            "per1MonthTotalCredits": 20000.0,
            "per1MonthResetTime": 1801411200000,
        }
    )
    session = RouteSession(_btp_routes(usage))
    provider = get_provider_class("bailian_token_plan")(
        session,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    quotas = {quota.window: quota for quota in snapshot.quotas}
    assert list(quotas) == ["5h", "1w", "1m"]
    assert quotas["5h"].enabled_default is False
    assert quotas["1w"].enabled_default is False
    assert quotas["1m"].enabled_default is True
    assert quotas["5h"].translation_key == "quota_5h"
    assert quotas["1w"].translation_key == "quota_weekly"
    assert quotas["1m"].translation_key == "quota_monthly"


def test_bailian_token_plan_auth_and_degrade():
    mint_err = (400, {"Code": "NoPermission", "Message": "not authorized AKID secret-example"})
    session = RouteSession(_btp_routes(_console_ok({}), mint=mint_err))
    provider = get_provider_class("bailian_token_plan")(
        session, {"access_key_id": "AKID", "access_key_secret": "secret-example"}
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError as err:
        assert "NoPermission" in str(err)
        assert "secret-example" not in str(err)
        assert "<REDACTED>" in str(err)
    else:
        raise AssertionError("mint NoPermission must raise ProviderAuthError")

    usage_err = RouteSession(
        _btp_routes(_console_err("BailianGateway.Team.NotAuthorised"))
    )
    provider = get_provider_class("bailian_token_plan")(
        usage_err,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError as err:
        assert "NotAuthorised" in str(err)
    else:
        raise AssertionError("console NotAuthorised must raise ProviderAuthError")

    internal_err = RouteSession(_btp_routes(_console_err("InternalError")))
    provider = get_provider_class("bailian_token_plan")(
        internal_err,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError:
        raise AssertionError("console InternalError must not be an auth error")
    except ProviderError:
        pass
    else:
        raise AssertionError("console InternalError must raise ProviderError")

    # subscription failure only loses the plan metadata; usage still works
    usage = _console_ok(
        {"per1MonthUsedCredits": 1.0, "per1MonthTotalCredits": 20000.0}
    )
    partial = RouteSession(
        _btp_routes(
            usage,
            subscription=_console_err("InternalError"),
            addon=_console_err("InternalError"),
        )
    )
    provider = get_provider_class("bailian_token_plan")(
        partial,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan is None
    assert snapshot.quotas[0].window == "1m"
    assert "addon_total_credits" not in snapshot.quotas[0].extra


def test_bailian_token_plan_token_cache_and_retry():
    usage = _console_ok(
        {"per1MonthUsedCredits": 1.0, "per1MonthTotalCredits": 20000.0}
    )
    session = RouteSession(_btp_routes(usage))
    provider = get_provider_class("bailian_token_plan")(
        session,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    asyncio.run(provider.async_fetch())
    asyncio.run(provider.async_fetch())
    mint_calls = [call for call in session.calls if "generateAccessToken" in call["url"]]
    assert len(mint_calls) == 1
    assert len(session.calls) == 7  # 1 mint + 2 * 3 console calls

    provider._token_expires = 0
    asyncio.run(provider.async_fetch())
    mint_calls = [call for call in session.calls if "generateAccessToken" in call["url"]]
    assert len(mint_calls) == 2

    # console session expiry: force re-mint and retry once
    expired_usage = _console_err("ConsoleNeedLogin")
    retry_session = RouteSession(
        [
            ("generateAccessToken", [ (200, {"cliAccessToken": "tok-a"}), (200, {"cliAccessToken": "tok-b"}) ]),
            ("/v2/usage", [(200, expired_usage), (200, usage)]),
            ("/v2/subscription", (200, _console_ok({"specCode": "lite"}))),
            ("/v2/addon/summary", (200, _console_ok({"activeCount": 0.0}))),
        ]
    )
    provider = get_provider_class("bailian_token_plan")(
        retry_session,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.quotas[0].window == "1m"
    mint_calls = [call for call in retry_session.calls if "generateAccessToken" in call["url"]]
    assert len(mint_calls) == 2


def test_bailian_token_plan_validation_and_registry():
    cls = get_provider_class("bailian_token_plan")
    assert cls.label == "Bailian Token Plan"
    assert cls.unofficial is True
    assert cls.has_monetary_balance is False
    assert (
        cls.unique_id(
            {"access_key_id": "AKID", "site": "domestic_ap_southeast_1"}
        )
        == "bailian-token-plan-domestic_ap_southeast_1-AKID"
    )
    try:
        cls.unique_id({})
    except ProviderAuthError:
        pass
    else:
        raise AssertionError("missing AccessKey ID must raise")

    unknown_site = RouteSession([])
    provider = cls(unknown_site, {"access_key_id": "AKID", "access_key_secret": "sk"})
    provider.config["site"] = "nowhere"
    try:
        asyncio.run(provider.async_fetch())
    except ProviderError as err:
        assert "site" in str(err)
    else:
        raise AssertionError("unknown site must raise ProviderError")

    empty_usage = RouteSession(_btp_routes(_console_ok({"unexpected": 1})))
    provider = cls(
        empty_usage, {"access_key_id": "AKID", "access_key_secret": "secret-example"}
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderError as err:
        assert "no quota windows" in str(err)
    else:
        raise AssertionError("empty usage must raise ProviderError")


def test_volc_ark_plan_remaining_days():
    end = datetime.now(timezone.utc) + timedelta(days=3, hours=5)
    start = end - timedelta(days=30)
    afp = {
        "ResponseMetadata": {"RequestId": "r1"},
        "Result": {
            "PlanType": "Small",
            "AFPMonthly": {"Quota": "1000", "Used": "100", "ResetTime": 1767600000000},
        },
    }
    plan_payload = {
        "ResponseMetadata": {"RequestId": "r2"},
        "Result": {
            "PlanType": "Small",
            "Status": "Running",
            "StartTime": start.isoformat(),
            "EndTime": end.isoformat(),
            "AutoRenew": False,
        },
    }
    session = FakeSession([(200, afp), (200, plan_payload)])
    provider = get_provider_class("volc_ark_plan")(
        session,
        {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan is not None
    assert snapshot.plan.plan_type == "Small"
    assert snapshot.plan.status == "Running"
    assert snapshot.plan.remaining_days == 3.0
    assert snapshot.plan.auto_renew is False
    assert session.calls[1]["data"] == b'{"Plan":"AgentPlan"}'
    assert "Action=GetPersonalPlan" in session.calls[1]["url"]

    # ResourceNotFound.Plan (no subscription) only drops the plan metadata
    session = FakeSession(
        [
            (200, afp),
            (
                400,
                {"ResponseMetadata": {"Error": {"Code": "ResourceNotFound.Plan", "Message": "none"}}},
            ),
        ]
    )
    provider = get_provider_class("volc_ark_plan")(
        session,
        {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan is None
    assert snapshot.quotas[0].window == "30d"
    assert snapshot.quotas[0].translation_key == "quota_monthly"



def test_quota_entity_key_and_translation_files():
    from custom_components.ai_balance.providers.base import QuotaItem

    a = QuotaItem(window="1m", label="x", unique_prefix="credits")
    b = QuotaItem(window="1m", label="x", unique_prefix="afp")
    assert a.entity_key == ("credits", "1m")
    assert a.entity_key != b.entity_key

    for name in (
        "strings.json",
        "translations/en.json",
        "translations/zh-Hans.json",
    ):
        data = json.loads(
            (ROOT / "custom_components/ai_balance" / name).read_text(encoding="utf-8")
        )
        sensors = data["entity"]["sensor"]
        for key in (
            "quota_5h",
            "quota_daily",
            "quota_weekly",
            "quota_monthly",
            "quota_window",
            "remaining_days",
        ):
            assert key in sensors, (name, key)
        assert "{window}" in sensors["quota_window"]["name"]


def test_bailian_token_plan_error_classification():
    usage = _console_err("InternalError")
    usage["data"]["errorMsg"] = "upstream forbidden by gateway policy"
    provider = get_provider_class("bailian_token_plan")(
        RouteSession(_btp_routes(usage)),
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError:
        raise AssertionError("non-auth code with forbidden message must not be auth")
    except ProviderError as err:
        assert "InternalError" in str(err)
    else:
        raise AssertionError("error expected")

    provider = get_provider_class("bailian_token_plan")(
        RouteSession(_btp_routes(_console_err("NoPermission"))),
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError:
        pass
    else:
        raise AssertionError("NoPermission code must raise ProviderAuthError")

    for mint_code, expected in (
        ("Forbidden.RAM", ProviderAuthError),
        ("InternalError", ProviderError),
    ):
        provider = get_provider_class("bailian_token_plan")(
            RouteSession(
                _btp_routes(
                    _console_ok({}),
                    mint=(400, {"Code": mint_code, "Message": "forbidden"}),
                )
            ),
            {"access_key_id": "AKID", "access_key_secret": "secret-example"},
        )
        try:
            asyncio.run(provider.async_fetch())
        except expected:
            pass
        else:
            raise AssertionError(f"{mint_code} should raise {expected.__name__}")


def test_bailian_token_plan_retry_still_expired():
    expired = _console_err("ConsoleNeedLogin")
    session = RouteSession(
        [
            (
                "generateAccessToken",
                [(200, {"cliAccessToken": "tok-a"}), (200, {"cliAccessToken": "tok-b"})],
            ),
            ("/v2/usage", [(200, expired), (200, expired)]),
            ("/v2/subscription", (200, _console_ok({"specCode": "lite"}))),
            ("/v2/addon/summary", (200, _console_ok({"activeCount": 0.0}))),
        ]
    )
    provider = get_provider_class("bailian_token_plan")(
        session,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    try:
        asyncio.run(provider.async_fetch())
    except ProviderAuthError as err:
        assert "ConsoleNeedLogin" in str(err)
    else:
        raise AssertionError("persistent ConsoleNeedLogin must raise ProviderAuthError")
    assert len([c for c in session.calls if "generateAccessToken" in c["url"]]) == 2
    assert len([c for c in session.calls if "/v2/usage" in unquote(c["url"])]) == 2


def test_bailian_token_plan_subscription_expired_triggers_retry():
    usage = _console_ok(
        {"per1MonthUsedCredits": 1.0, "per1MonthTotalCredits": 20000.0}
    )
    expired = _console_err("ConsoleNeedLogin")
    success = _console_ok({"specCode": "lite", "remainingDays": 5, "status": "VALID"})
    session = RouteSession(
        [
            (
                "generateAccessToken",
                [(200, {"cliAccessToken": "tok-a"}), (200, {"cliAccessToken": "tok-b"})],
            ),
            ("/v2/usage", (200, usage)),
            ("/v2/subscription", [(200, expired), (200, success)]),
            ("/v2/addon/summary", (200, _console_ok({"activeCount": 0.0}))),
        ]
    )
    provider = get_provider_class("bailian_token_plan")(
        session,
        {"access_key_id": "AKID", "access_key_secret": "secret-example"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan is not None
    assert snapshot.plan.remaining_days == 5.0
    assert len([c for c in session.calls if "generateAccessToken" in c["url"]]) == 2
    assert len([c for c in session.calls if "/v2/usage" in unquote(c["url"])]) == 2
    assert len([c for c in session.calls if "/v2/subscription" in unquote(c["url"])]) == 2


def test_bailian_token_plan_intl_site_and_cornerstone():
    usage = _console_ok(
        {"per1MonthUsedCredits": 1.0, "per1MonthTotalCredits": 20000.0}
    )
    session = RouteSession(_btp_routes(usage))
    provider = get_provider_class("bailian_token_plan")(
        session,
        {
            "access_key_id": "AKID",
            "access_key_secret": "secret-example",
            "site": "intl_ap_southeast_1",
        },
    )
    asyncio.run(provider.async_fetch())
    console = next(c for c in session.calls if "/cli/api.json" in c["url"])
    assert "bailian-singapore-cs.alibabacloud.com" in console["url"]
    assert "action=IntlBroadScopeAspnGateway" in console["url"]
    form = parse_qs(console["data"].decode("utf-8"))
    params = json.loads(form["params"][0])
    assert params["Data"]["cornerstoneParam"]["consoleSite"] == "BAILIAN_ALIYUN"
    mint = session.calls[0]
    assert "modelstudio.ap-southeast-1.aliyuncs.com" in mint["url"]


def test_get_json_allow_4xx_json_403():
    from custom_components.ai_balance.providers.base import BaseProvider

    class Probe(BaseProvider):
        key = "probe"
        label = "Probe"

    session = FakeSession((403, {"Code": "Forbidden", "Message": "nope"}))
    payload = asyncio.run(
        Probe(session, {})._get_json("https://example.test/", allow_4xx_json=True)
    )
    assert payload["Code"] == "Forbidden"

    session = FakeSession((403, {"Code": "Forbidden", "Message": "nope"}))
    try:
        asyncio.run(Probe(session, {})._get_json("https://example.test/"))
    except ProviderAuthError:
        pass
    else:
        raise AssertionError("403 without allow_4xx_json must still be auth")


def _volc_afp_payload():
    return {
        "ResponseMetadata": {"RequestId": "r1"},
        "Result": {
            "PlanType": "Small",
            "AFPMonthly": {"Quota": "1000", "Used": "100", "ResetTime": 1767600000000},
        },
    }


def test_volc_ark_plan_remaining_days_edge_cases():
    now = datetime.now(timezone.utc)
    for end_value, expected in (
        ("not-a-date", None),
        ((now - timedelta(days=2)).isoformat(), 0.0),
    ):
        plan_payload = {
            "ResponseMetadata": {"RequestId": "r2"},
            "Result": {
                "PlanType": "Small",
                "Status": "Running",
                "StartTime": "2026-01-01T00:00:00+08:00",
                "EndTime": end_value,
                "AutoRenew": False,
            },
        }
        session = FakeSession([(200, _volc_afp_payload()), (200, plan_payload)])
        provider = get_provider_class("volc_ark_plan")(
            session,
            {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
        )
        snapshot = asyncio.run(provider.async_fetch())
        assert snapshot.plan is not None
        if expected is None:
            assert snapshot.plan.remaining_days is None
            assert snapshot.plan.end_time is None
        else:
            assert snapshot.plan.remaining_days == expected

    # naive ISO timestamp is treated as UTC
    plan_payload = {
        "ResponseMetadata": {"RequestId": "r2"},
        "Result": {
            "PlanType": "Small",
            "Status": "Running",
            "StartTime": "2026-01-01T00:00:00",
            "EndTime": "2030-01-01T00:00:00",
            "AutoRenew": False,
        },
    }
    session = FakeSession([(200, _volc_afp_payload()), (200, plan_payload)])
    provider = get_provider_class("volc_ark_plan")(
        session,
        {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan.end_time.utcoffset().total_seconds() == 0
    assert snapshot.plan.remaining_days is not None and snapshot.plan.remaining_days > 1000

    # a timeout while fetching the plan must not fail the AFP quotas
    session = FakeSession([(200, _volc_afp_payload()), asyncio.TimeoutError()])
    provider = get_provider_class("volc_ark_plan")(
        session,
        {"access_key_id": "AKLT-test", "access_key_secret": "secret-test"},
    )
    snapshot = asyncio.run(provider.async_fetch())
    assert snapshot.plan is None
    assert snapshot.quotas and snapshot.quotas[0].window == "30d"
    assert len(session.calls) == 2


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

"""Constants for the AI Balance integration."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "ai_balance"
NAME: Final = "AI Balance"
VERSION: Final = "0.4.0"

CONF_PROVIDER: Final = "provider"
CONF_ACCOUNT_NAME: Final = "account_name"

# Provider credential fields
CONF_API_KEY: Final = "api_key"
CONF_ACCESS_TOKEN: Final = "access_token"
CONF_USER_ID: Final = "user_id"
CONF_QUOTA_PER_USD: Final = "quota_per_usd"
CONF_ACCESS_KEY_ID: Final = "access_key_id"
CONF_ACCESS_KEY_SECRET: Final = "access_key_secret"
CONF_SITE: Final = "site"

# Options
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_LOW_BALANCE_THRESHOLD: Final = "low_balance_threshold"

DEFAULT_SCAN_INTERVAL_MINUTES: Final = 60
MIN_SCAN_INTERVAL_MINUTES: Final = 10
MAX_SCAN_INTERVAL_MINUTES: Final = 1440

DEFAULT_LOW_BALANCE_THRESHOLD: Final = 0.0
DEFAULT_VAPI_QUOTA_PER_USD: Final = 500_000

MANUAL_REFRESH_COOLDOWN_SECONDS: Final = 30

PLATFORMS: Final = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]

# Keys that must never be written to logs, diagnostics or state attributes.
SECRET_KEYS: Final = (
    CONF_API_KEY,
    CONF_ACCESS_TOKEN,
    CONF_ACCESS_KEY_ID,
    CONF_ACCESS_KEY_SECRET,
)

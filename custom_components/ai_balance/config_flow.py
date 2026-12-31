"""Config and options flow for AI Balance."""

from __future__ import annotations

import logging
from typing import Any, Mapping

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_ACCESS_KEY_ID,
    CONF_ACCESS_KEY_SECRET,
    CONF_ACCESS_TOKEN,
    CONF_ACCOUNT_NAME,
    CONF_API_KEY,
    CONF_LOW_BALANCE_THRESHOLD,
    CONF_PROVIDER,
    CONF_QUOTA_PER_USD,
    CONF_SCAN_INTERVAL,
    CONF_SITE,
    CONF_USER_ID,
    DEFAULT_LOW_BALANCE_THRESHOLD,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_VAPI_QUOTA_PER_USD,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .providers import PROVIDER_MENU, PROVIDERS, get_provider_class
from .providers.bailian_token_plan import DEFAULT_SITE, SITES
from .providers.base import ProviderAuthError, ProviderError

_LOGGER = logging.getLogger(__name__)

_SECRET_TEXT = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)
_PLAIN_TEXT = selector.TextSelector()


def _strip_strings(data: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise pasted credentials and labels before storing or comparing."""

    return {
        key: value.strip() if isinstance(value, str) else value
        for key, value in data.items()
    }


def _basic_schema(key: str) -> vol.Schema:
    """Credential form for a provider."""

    if key == "vapi":
        return vol.Schema(
            {
                vol.Required(CONF_ACCESS_TOKEN): _SECRET_TEXT,
                vol.Required(CONF_USER_ID): _PLAIN_TEXT,
                vol.Optional(CONF_ACCOUNT_NAME, default=""): _PLAIN_TEXT,
                vol.Optional(
                    CONF_QUOTA_PER_USD, default=DEFAULT_VAPI_QUOTA_PER_USD
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
            }
        )
    if key == "bailian_token_plan":
        return vol.Schema(
            {
                vol.Required(CONF_ACCESS_KEY_ID): _PLAIN_TEXT,
                vol.Required(CONF_ACCESS_KEY_SECRET): _SECRET_TEXT,
                vol.Required(CONF_SITE, default=DEFAULT_SITE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(SITES),
                        translation_key="bailian_token_plan_site",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_ACCOUNT_NAME, default=""): _PLAIN_TEXT,
            }
        )
    if key in ("bailian", "volc_ark_plan"):
        return vol.Schema(
            {
                vol.Required(CONF_ACCESS_KEY_ID): _PLAIN_TEXT,
                vol.Required(CONF_ACCESS_KEY_SECRET): _SECRET_TEXT,
                vol.Optional(CONF_ACCOUNT_NAME, default=""): _PLAIN_TEXT,
            }
        )
    return vol.Schema(
        {
            vol.Required(CONF_API_KEY): _SECRET_TEXT,
            vol.Optional(CONF_ACCOUNT_NAME, default=""): _PLAIN_TEXT,
        }
    )


def _reauth_schema(key: str, data: Mapping[str, Any]) -> vol.Schema:
    """Only the credential fields that can go stale."""

    if key == "vapi":
        return vol.Schema({vol.Required(CONF_ACCESS_TOKEN): _SECRET_TEXT})
    if key in ("bailian", "volc_ark_plan", "bailian_token_plan"):
        # The AccessKey ID is the account identity; only rotate the secret here.
        return vol.Schema({vol.Required(CONF_ACCESS_KEY_SECRET): _SECRET_TEXT})
    return vol.Schema({vol.Required(CONF_API_KEY): _SECRET_TEXT})


class AiBalanceConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """One config entry per provider account."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        return self.async_show_menu(step_id="user", menu_options=list(PROVIDER_MENU))

    async def async_step_vapi(self, user_input=None):
        return await self._async_provider_step("vapi", user_input)

    async def async_step_deepseek(self, user_input=None):
        return await self._async_provider_step("deepseek", user_input)

    async def async_step_mimo(self, user_input=None):
        return await self._async_provider_step("mimo", user_input)

    async def async_step_bailian(self, user_input=None):
        return await self._async_provider_step("bailian", user_input)

    async def async_step_glm(self, user_input=None):
        return await self._async_provider_step("glm", user_input)

    async def async_step_kimi(self, user_input=None):
        return await self._async_provider_step("kimi", user_input)

    async def async_step_volc_ark_plan(self, user_input=None):
        return await self._async_provider_step("volc_ark_plan", user_input)

    async def async_step_bailian_token_plan(self, user_input=None):
        return await self._async_provider_step("bailian_token_plan", user_input)

    async def _async_provider_step(self, key: str, user_input: dict[str, Any] | None):
        cls = PROVIDERS[key]
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _strip_strings(user_input)
            data = {CONF_PROVIDER: key, **user_input}
            error = await self._validate(self.hass, key, data)
            if error:
                errors["base"] = error
            else:
                unique = f"{key}:{cls.unique_id(data)}"
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured()
                account_name = str(data.get(CONF_ACCOUNT_NAME) or "").strip()
                title = f"{cls.label} · {account_name}" if account_name else cls.label
                return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id=key,
            data_schema=_basic_schema(key),
            errors=errors,
            description_placeholders={
                "docs_url": cls.docs_url,
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None):
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        key = str(entry.data.get(CONF_PROVIDER))
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _strip_strings(user_input)
            data = {**entry.data, **user_input}
            error = await self._validate(self.hass, key, data)
            if error:
                errors["base"] = error
            else:
                new_unique = f"{key}:{get_provider_class(key).unique_id(data)}"
                for other in self.hass.config_entries.async_entries(DOMAIN):
                    if (
                        other.entry_id != entry.entry_id
                        and other.unique_id == new_unique
                    ):
                        return self.async_abort(reason="already_configured")
                kwargs: dict[str, Any] = {
                    "data_updates": user_input,
                    "reason": "reauth_successful",
                }
                if entry.unique_id != new_unique:
                    kwargs["unique_id"] = new_unique
                return self.async_update_reload_and_abort(entry, **kwargs)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_reauth_schema(key, entry.data),
            errors=errors,
            description_placeholders={
                "provider": get_provider_class(key).label,
                "docs_url": get_provider_class(key).docs_url,
            },
        )

    async def _validate(
        self, hass, key: str, data: Mapping[str, Any]
    ) -> str | None:
        provider = get_provider_class(key)(
            async_get_clientsession(hass), data
        )
        try:
            await provider.async_fetch()
        except ProviderAuthError:
            return "invalid_auth"
        except ProviderError as err:
            _LOGGER.debug("Validation failed for %s: %s", key, err)
            return "cannot_connect"
        except Exception:  # noqa: BLE001 - never leak a stack trace into the form
            _LOGGER.exception("Unexpected validation error for %s", key)
            return "unknown"
        return None

    @staticmethod
    def async_get_options_flow(config_entry):
        return AiBalanceOptionsFlow()


class AiBalanceOptionsFlow(config_entries.OptionsFlowWithReload):
    """Polling interval and (for monetary providers) low-balance threshold."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self.config_entry.options
        key = str(self.config_entry.data.get(CONF_PROVIDER) or "")
        provider_cls = get_provider_class(key) if key in PROVIDERS else None
        schema: dict[Any, Any] = {
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=options.get(
                    CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
                ),
            ): vol.All(
                vol.Coerce(int),
                vol.Range(
                    min=MIN_SCAN_INTERVAL_MINUTES,
                    max=MAX_SCAN_INTERVAL_MINUTES,
                ),
            ),
        }
        if provider_cls is None or provider_cls.has_monetary_balance:
            schema[
                vol.Optional(
                    CONF_LOW_BALANCE_THRESHOLD,
                    default=options.get(
                        CONF_LOW_BALANCE_THRESHOLD,
                        DEFAULT_LOW_BALANCE_THRESHOLD,
                    ),
                )
            ] = vol.All(vol.Coerce(float), vol.Range(min=0))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema),
        )

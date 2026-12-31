"""Provider registry."""

from __future__ import annotations

from typing import Final

from .bailian import BailianProvider
from .bailian_token_plan import BailianTokenPlanProvider
from .base import BaseProvider, BalanceItem, BalanceSnapshot, ProviderAuthError, ProviderError
from .deepseek import DeepSeekProvider
from .glm import GlmProvider
from .kimi import KimiProvider
from .mimo import MimoProvider
from .vapi import VapiProvider
from .volc_ark_plan import VolcArkAgentPlanProvider

PROVIDERS: Final[dict[str, type[BaseProvider]]] = {
    provider.key: provider
    for provider in (
        VapiProvider,
        DeepSeekProvider,
        MimoProvider,
        BailianProvider,
        BailianTokenPlanProvider,
        GlmProvider,
        KimiProvider,
        VolcArkAgentPlanProvider,
    )
}

# Menu order in the config flow, grouped roughly by auth style.
PROVIDER_MENU: Final[tuple[str, ...]] = (
    "vapi",
    "deepseek",
    "mimo",
    "bailian",
    "bailian_token_plan",
    "glm",
    "kimi",
    "volc_ark_plan",
)


def get_provider_class(key: str) -> type[BaseProvider]:
    try:
        return PROVIDERS[key]
    except KeyError as err:
        raise ValueError(f"unknown provider: {key!r}") from err

"""Picks the billing adapter by provider type (ADR-031 §6)."""

from __future__ import annotations

from plummy.application.usage.billing import BillingClient
from plummy.domain.ai import ProviderType
from plummy.infrastructure.http.safe_client import SafeHttpClient
from plummy.infrastructure.integrations.billing.anthropic import AnthropicBilling
from plummy.infrastructure.integrations.billing.openai import OpenAIBilling


class HttpBillingGateway:
    def __init__(self, http: SafeHttpClient) -> None:
        self._http = http

    def client(self, provider_type: ProviderType) -> BillingClient | None:
        if provider_type is ProviderType.OPENAI:
            return OpenAIBilling(self._http)
        if provider_type is ProviderType.ANTHROPIC:
            return AnthropicBilling(self._http)
        return None

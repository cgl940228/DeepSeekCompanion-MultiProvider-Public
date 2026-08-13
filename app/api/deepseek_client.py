"""Backward-compatible imports for older tests and extensions."""

from app.api.provider_catalog import provider_models
from app.api.provider_client import (
    APIConfig,
    ProviderClient,
    ProviderError,
    friendly_error,
    openai_chat_payload,
)


MODEL_CHOICES = provider_models("deepseek")
DeepSeekClient = ProviderClient
DeepSeekError = ProviderError
chat_payload = openai_chat_payload

__all__ = (
    "APIConfig",
    "DeepSeekClient",
    "DeepSeekError",
    "MODEL_CHOICES",
    "chat_payload",
    "friendly_error",
)

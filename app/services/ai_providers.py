from collections.abc import Sequence
from typing import Any, Protocol

import httpx

from app.database.config import settings


SUPPORTED_PROVIDERS = {"openai", "openai_compatible"}
PROVIDER_NAMES = {
    "openai": "OpenAI",
    "openai_compatible": "OpenAI-compatible",
}


class AIProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class AIProvider(Protocol):
    provider_id: str
    model: str

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        response_format: dict[str, str] | None = None,
        temperature: float | None = None,
    ) -> str:
        ...


class OpenAICompatibleProvider:
    def __init__(self, provider_id: str, model: str) -> None:
        self.provider_id = provider_id
        self.model = model

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        response_format: dict[str, str] | None = None,
        temperature: float | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
        }
        if response_format is not None:
            body["response_format"] = response_format
        if temperature is not None:
            body["temperature"] = temperature

        try:
            async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json=body,
                )
                response.raise_for_status()
                payload = response.json()
        except httpx.TimeoutException as error:
            raise AIProviderError("The AI provider request timed out.", 504) from error
        except httpx.HTTPStatusError as error:
            raise AIProviderError(
                f"The AI provider rejected the request (HTTP {error.response.status_code})."
            ) from error
        except httpx.HTTPError as error:
            raise AIProviderError("Could not connect to the configured AI provider.") from error
        except ValueError as error:
            raise AIProviderError("The AI provider returned invalid JSON.") from error

        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise AIProviderError("The AI provider returned an invalid response.") from error
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("The AI provider returned an empty response.")
        return content.strip()


def get_ai_provider(provider_id: str | None = None, model: str | None = None) -> AIProvider:
    configured_provider = settings.llm_provider.strip().lower()
    if configured_provider not in SUPPORTED_PROVIDERS:
        raise AIProviderError(
            "AI chat is not configured. Set LLM_PROVIDER and LLM_API_KEY on the API server.",
            503,
        )
    selected_provider = (provider_id or configured_provider).strip().lower()
    if selected_provider != configured_provider:
        raise AIProviderError("The selected AI provider is not enabled on this server.", 400)
    if not settings.llm_api_key:
        raise AIProviderError("AI chat is not configured. Set LLM_API_KEY on the API server.", 503)

    selected_model = (model or settings.llm_model).strip()
    if not selected_model:
        raise AIProviderError("The selected AI model cannot be empty.", 400)
    return OpenAICompatibleProvider(selected_provider, selected_model)


def get_provider_options() -> list[dict[str, str | bool]]:
    configured_provider = settings.llm_provider.strip().lower()
    if configured_provider not in SUPPORTED_PROVIDERS:
        return []
    return [
        {
            "id": configured_provider,
            "name": PROVIDER_NAMES[configured_provider],
            "model": settings.llm_model,
            "available": bool(settings.llm_api_key),
        }
    ]

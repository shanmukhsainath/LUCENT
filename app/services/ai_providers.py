from collections.abc import Sequence
from typing import Any, Protocol
from collections.abc import AsyncIterator
import json

import httpx

from app.database.config import settings


SUPPORTED_PROVIDERS = {"openai", "openai_compatible", "groq"}
PROVIDER_NAMES = {
    "openai": "OpenAI",
    "openai_compatible": "OpenAI-compatible",
    "groq": "Groq",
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

    def stream(self, messages: Sequence[dict[str, str]]) -> AsyncIterator[str]:
        ...


class GroqProvider:
    provider_id = "groq"

    def __init__(self, model: str) -> None:
        self.model = model

    @staticmethod
    def _public_error(error: Exception) -> AIProviderError:
        name = type(error).__name__
        status_code = getattr(error, "status_code", None)
        if name == "APITimeoutError":
            return AIProviderError("Groq did not respond before the request timed out.", 504)
        if name == "APIConnectionError":
            return AIProviderError("MeetMind could not connect to Groq. Try again shortly.", 503)
        if name == "AuthenticationError" or status_code == 401:
            return AIProviderError("Groq rejected the server API key. Check GROQ_API_KEY.", 503)
        if name in {"RateLimitError", "InsufficientQuotaError"} or status_code in {402, 429}:
            return AIProviderError("Groq rate limit or quota reached. Try again later.", 429)
        if status_code == 400:
            return AIProviderError("Groq could not process this request. Check the message and model configuration.", 502)
        return AIProviderError("Groq is temporarily unavailable. Try again shortly.", 502)

    @staticmethod
    def _sdk():
        try:
            from groq import AsyncGroq
        except ImportError as error:
            raise AIProviderError("The Groq Python SDK is not installed on the API server.", 503) from error
        return AsyncGroq

    async def complete(self, messages: Sequence[dict[str, str]], *, response_format=None, temperature=None) -> str:
        AsyncGroq = self._sdk()
        try:
            async with AsyncGroq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_seconds, max_retries=0) as client:
                result = await client.chat.completions.create(model=self.model, messages=list(messages))
            content = result.choices[0].message.content
        except AIProviderError:
            raise
        except Exception as error:
            raise self._public_error(error) from error
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("Groq returned an empty response.")
        return content.strip()

    async def stream(self, messages: Sequence[dict[str, str]]) -> AsyncIterator[str]:
        AsyncGroq = self._sdk()
        try:
            async with AsyncGroq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_seconds, max_retries=0) as client:
                response = await client.chat.completions.create(model=self.model, messages=list(messages), stream=True)
                async for chunk in response:
                    delta = chunk.choices[0].delta
                    content = getattr(delta, "content", None)
                    if isinstance(content, str) and content:
                        yield content
        except AIProviderError:
            raise
        except Exception as error:
            raise self._public_error(error) from error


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

    async def stream(self, messages: Sequence[dict[str, str]]) -> AsyncIterator[str]:
        body = {"model": self.model, "messages": list(messages), "stream": True}
        try:
            async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json=body,
                ) as response:
                    if response.status_code >= 400:
                        code = 429 if response.status_code == 429 else 502
                        raise AIProviderError(
                            f"The AI provider rejected the request (HTTP {response.status_code}).", code
                        )
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            event = json.loads(data)
                            chunk = event["choices"][0]["delta"].get("content")
                        except (ValueError, KeyError, IndexError, TypeError):
                            continue
                        if isinstance(chunk, str) and chunk:
                            yield chunk
        except AIProviderError:
            raise
        except httpx.TimeoutException as error:
            raise AIProviderError("The AI provider request timed out.", 504) from error
        except httpx.HTTPError as error:
            raise AIProviderError("Could not connect to the configured AI provider.", 503) from error


def get_ai_provider(provider_id: str | None = None, model: str | None = None) -> AIProvider:
    default_provider = "groq" if settings.groq_api_key else settings.llm_provider.strip().lower()
    if default_provider not in SUPPORTED_PROVIDERS:
        raise AIProviderError(
            "AI chat is not configured. Set GROQ_API_KEY on the API server to enable MeetMind AI.",
            503,
        )
    selected_provider = (provider_id or default_provider).strip().lower()
    if selected_provider == "groq":
        if not settings.groq_api_key:
            raise AIProviderError("AI chat is not configured. Set GROQ_API_KEY on the API server.", 503)
        selected_model = settings.groq_model.strip()
        requested_model = (model or selected_model).strip()
        if requested_model != selected_model:
            raise AIProviderError("This conversation is configured for the MeetMind Groq model.", 400)
        provider = GroqProvider(selected_model)
        return provider
    if selected_provider not in {"openai", "openai_compatible"} or settings.llm_provider.strip().lower() != selected_provider:
        raise AIProviderError("The selected AI provider is not enabled on this server.", 400)
    if not settings.llm_api_key:
        raise AIProviderError("AI chat is not configured. Set LLM_API_KEY on the API server.", 503)

    selected_model = (model or settings.llm_model).strip()
    if not selected_model:
        raise AIProviderError("The selected AI model cannot be empty.", 400)
    return OpenAICompatibleProvider(selected_provider, selected_model)


def get_provider_options() -> list[dict[str, str | bool]]:
    configured_provider = "groq" if settings.groq_api_key else settings.llm_provider.strip().lower()
    options = []
    if configured_provider in SUPPORTED_PROVIDERS:
        options.append(
        {
            "id": configured_provider,
            "name": PROVIDER_NAMES[configured_provider],
            "model": settings.groq_model if configured_provider == "groq" else settings.llm_model,
            "available": bool(settings.groq_api_key if configured_provider == "groq" else settings.llm_api_key),
        }
        )
    legacy_provider = settings.llm_provider.strip().lower()
    if settings.groq_api_key and legacy_provider in {"openai", "openai_compatible"} and settings.llm_api_key:
        options.append({"id": legacy_provider, "name": PROVIDER_NAMES[legacy_provider],
                        "model": settings.llm_model, "available": True})
    return options

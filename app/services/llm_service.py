import json
from typing import Any, Protocol

from app.database.config import settings
from app.services.ai_providers import AIProviderError, get_ai_provider


class LLMServiceError(RuntimeError):
    """Raised when the configured language model cannot produce a response."""


class LLMService(Protocol):
    async def generate_structured(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Generate a JSON object without inventing unsupported facts."""


class OpenAICompatibleLLMService:
    def __init__(self) -> None:
        try:
            self.provider = get_ai_provider()
        except AIProviderError as error:
            raise LLMServiceError(str(error)) from error

    async def generate_structured(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        try:
            content = await self.provider.complete(
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0,
            )
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise LLMServiceError("The LLM returned a JSON value instead of an object.")
            return parsed
        except AIProviderError as error:
            raise LLMServiceError(str(error)) from error
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise LLMServiceError("The configured LLM failed to return valid structured output.") from error


class DisabledLLMService:
    async def generate_structured(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise LLMServiceError("LLM summarization is disabled. Configure LLM_PROVIDER and LLM_API_KEY.")


def get_llm_service() -> LLMService:
    if settings.llm_provider.lower() in {"openai", "openai_compatible"}:
        return OpenAICompatibleLLMService()
    return DisabledLLMService()

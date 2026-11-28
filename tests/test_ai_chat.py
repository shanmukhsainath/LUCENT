import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.ai import _context_messages, list_conversation_messages, send_message
from app.models import AIConversation, AIConversationMessage
from app.schemas.ai import SendAIMessageRequest
from app.services.ai_providers import AIProviderError, GroqProvider, OpenAICompatibleProvider, get_ai_provider


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class FakeSession:
    def __init__(self, conversation=None, messages=None):
        self.conversation = conversation
        self.messages = list(messages or [])
        self.commits = 0

    def scalar(self, _statement):
        return self.conversation

    def scalars(self, _statement):
        return FakeResult(sorted(self.messages, key=lambda message: message.created_at, reverse=True))

    def add(self, instance):
        if isinstance(instance, AIConversationMessage):
            instance.id = instance.id or uuid4()
            instance.created_at = instance.created_at or datetime.now(timezone.utc)
            instance.updated_at = instance.updated_at or instance.created_at
            self.messages.append(instance)

    def commit(self):
        self.commits += 1

    def refresh(self, instance):
        instance.id = instance.id or uuid4()
        instance.created_at = instance.created_at or datetime.now(timezone.utc)
        instance.updated_at = instance.updated_at or instance.created_at


class FakeHTTPResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": "Provider reply."}}]}


class FakeAsyncClient:
    def __init__(self):
        self.request = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc_value, _traceback):
        return None

    async def post(self, url, *, headers, json):
        self.request = (url, headers, json)
        return FakeHTTPResponse()


class FakeGroqClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc_value, _traceback):
        return None

    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **_kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Groq reply."))])


class FakeGroqStreamClient(FakeGroqClient):
    async def create(self, **kwargs):
        if not kwargs.get("stream"):
            return await super().create(**kwargs)

        async def chunks():
            for content in ("Groq", " streaming", " reply."):
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))])

        return chunks()


def conversation():
    return AIConversation(
        id=uuid4(),
        user_id=uuid4(),
        title="New conversation",
        provider="openai_compatible",
        model="test-model",
    )


class AIChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_messages_are_private_to_the_conversation_owner(self):
        room = conversation()
        db = FakeSession()
        stranger = SimpleNamespace(id=uuid4())

        with self.assertRaises(HTTPException) as raised:
            list_conversation_messages(room.id, stranger, db)

        self.assertEqual(raised.exception.status_code, 404)

    async def test_message_uses_recent_context_and_persists_both_roles(self):
        room = conversation()
        current_user = SimpleNamespace(id=room.user_id)
        db = FakeSession(room)
        provider = SimpleNamespace(complete=AsyncMock(return_value="A useful answer."))

        with patch("app.api.ai.get_ai_provider", return_value=provider):
            turn = await send_message(
                room.id,
                SendAIMessageRequest(content="  Explain this clearly.  "),
                current_user,
                db,
            )

        self.assertEqual(turn.user_message.content, "Explain this clearly.")
        self.assertEqual(turn.assistant_message.content, "A useful answer.")
        self.assertEqual([message.role for message in db.messages], ["user", "assistant"])
        self.assertEqual(room.title, "Explain this clearly.")
        self.assertEqual(db.commits, 3)
        prompt = provider.complete.await_args.args[0]
        self.assertEqual([message["role"] for message in prompt], ["system", "user"])
        self.assertEqual(prompt[-1]["content"], "Explain this clearly.")

    async def test_provider_failure_keeps_the_user_message_for_history(self):
        room = conversation()
        current_user = SimpleNamespace(id=room.user_id)
        db = FakeSession(room)
        provider = SimpleNamespace(
            complete=AsyncMock(side_effect=AIProviderError("Provider unavailable.", 502))
        )

        with patch("app.api.ai.get_ai_provider", return_value=provider):
            with self.assertRaises(HTTPException) as raised:
                await send_message(
                    room.id,
                    SendAIMessageRequest(content="Remember this question."),
                    current_user,
                    db,
                )

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(len(db.messages), 1)
        self.assertEqual(db.messages[0].role, "user")
        self.assertEqual(db.commits, 2)

    async def test_context_is_bounded_and_keeps_newest_messages(self):
        messages = [
            AIConversationMessage(role="user", content="Earlier"),
            AIConversationMessage(role="assistant", content="More recent"),
        ]

        prompt = _context_messages(messages)

        self.assertEqual(prompt[0]["role"], "system")
        self.assertEqual(prompt[1:], [
            {"role": "user", "content": "Earlier"},
            {"role": "assistant", "content": "More recent"},
        ])

    async def test_provider_factory_uses_server_credentials_and_selected_model(self):
        with (
            patch("app.services.ai_providers.settings.llm_provider", "openai_compatible"),
            patch("app.services.ai_providers.settings.llm_api_key", "test-only-key"),
            patch("app.services.ai_providers.settings.llm_model", "default-model"),
        ):
            provider = get_ai_provider("openai_compatible", "selected-model")

        self.assertEqual(provider.provider_id, "openai_compatible")
        self.assertEqual(provider.model, "selected-model")

    async def test_openai_compatible_provider_sends_chat_completion_request(self):
        client = FakeAsyncClient()
        provider = OpenAICompatibleProvider("openai_compatible", "test-model")

        with (
            patch("app.services.ai_providers.settings.llm_api_key", "test-only-key"),
            patch("app.services.ai_providers.settings.llm_base_url", "https://llm.example/v1"),
            patch("app.services.ai_providers.settings.llm_timeout_seconds", 5),
            patch("app.services.ai_providers.httpx.AsyncClient", return_value=client),
        ):
            content = await provider.complete(
                [{"role": "user", "content": "Hello"}],
                response_format={"type": "json_object"},
                temperature=0,
            )

        self.assertEqual(content, "Provider reply.")
        self.assertEqual(client.request[0], "https://llm.example/v1/chat/completions")
        self.assertEqual(client.request[1]["Authorization"], "Bearer test-only-key")
        self.assertEqual(client.request[2]["model"], "test-model")
        self.assertEqual(client.request[2]["response_format"], {"type": "json_object"})
        self.assertEqual(client.request[2]["temperature"], 0)

    async def test_groq_provider_uses_configured_oss_model_and_returns_completion(self):
        client = FakeGroqClient()
        provider = GroqProvider("openai/gpt-oss-20b")
        with (
            patch("app.services.ai_providers.settings.groq_api_key", "test-only-key"),
            patch("app.services.ai_providers.settings.llm_timeout_seconds", 5),
            patch.object(GroqProvider, "_sdk", return_value=lambda **_kwargs: client),
        ):
            answer = await provider.complete([{"role": "user", "content": "Hello"}])
        self.assertEqual(answer, "Groq reply.")

    async def test_groq_provider_streams_completion_deltas(self):
        client = FakeGroqStreamClient()
        provider = GroqProvider("openai/gpt-oss-20b")
        with (
            patch("app.services.ai_providers.settings.groq_api_key", "test-only-key"),
            patch("app.services.ai_providers.settings.llm_timeout_seconds", 5),
            patch.object(GroqProvider, "_sdk", return_value=lambda **_kwargs: client),
        ):
            chunks = [chunk async for chunk in provider.stream([{"role": "user", "content": "Hello"}])]
        self.assertEqual("".join(chunks), "Groq streaming reply.")

    async def test_ai_message_stream_persists_both_message_roles(self):
        room = conversation()
        current_user = SimpleNamespace(id=room.user_id)
        db = FakeSession(room)

        async def tokens(_messages):
            yield "A "
            yield "streamed answer."

        provider = SimpleNamespace(complete=AsyncMock(), stream=tokens)
        with patch("app.api.ai.get_ai_provider", return_value=provider):
            response = await send_message(
                room.id,
                SendAIMessageRequest(content="Stream this."),
                current_user,
                db,
                stream=True,
            )
        events = [event async for event in response.body_iterator]
        payload = "".join(events)
        self.assertIn("event: delta", payload)
        self.assertIn("streamed answer.", payload)
        self.assertEqual([message.role for message in db.messages], ["user", "assistant"])


# Conversational AI text chat

The authenticated AI chat module stores conversations and messages in the application database. Each conversation belongs to its creating user; attempts to read another user's conversation return `404`.

## Provider configuration

Configure these values in the backend environment. The API key must never be placed in browser code:

```env
LLM_PROVIDER=openai_compatible
LLM_API_KEY=your-provider-key
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
LLM_TIMEOUT_SECONDS=60
```

`LLM_PROVIDER` accepts `openai` or `openai_compatible`. The latter can point to another service that implements the OpenAI Chat Completions API by changing `LLM_BASE_URL`. When the provider or key is unavailable, the UI reports that state rather than returning mock responses. Existing meeting summaries use the same provider adapter.

Conversation messages are sent to the configured provider to generate responses. The request includes the system instruction and up to the latest 20 messages, bounded to 24,000 characters. User messages are saved before the provider call; if the provider fails, the saved message remains in history and the API returns an explicit error.

## API

All endpoints require the existing bearer-token authentication:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/ai/providers` | Return configured provider/model availability without exposing credentials |
| `GET` | `/api/ai/conversations` | List the signed-in user's recent conversations |
| `POST` | `/api/ai/conversations` | Create a conversation with a provider and model |
| `GET` | `/api/ai/conversations/{id}/messages` | Read messages after ownership validation |
| `POST` | `/api/ai/conversations/{id}/messages` | Save a user message and request an AI response |

Example create request:

```json
{
  "provider": "openai_compatible",
  "model": "gpt-4o-mini"
}
```

Example message request:

```json
{
  "content": "Summarize the key tradeoffs."
}
```

## Database

Apply the additive conversation-storage migration with:

```powershell
python -m alembic upgrade head
```

This adds `ai_conversations` and `ai_conversation_messages`; it does not recreate existing tables.

## Current scope

This module delivers authenticated text chat, provider configuration, contextual requests, and persisted history. Token streaming, voice/video interaction in the standalone AI chat, provider-specific adapters beyond OpenAI-compatible APIs, and message deletion are not included yet. A separate Agora voice assistant is available inside live meetings; see [Agora AI assistant and shared whiteboard](./agora-ai-whiteboard.md).

# MeetMind AI chat

MeetMind AI chat uses the existing authenticated conversation and message tables. Conversations are owner-scoped; endpoints return `404` for another user's conversation. The Groq API key stays on the backend.

## Backend configuration

Set the following in the API server environment or its ignored `.env` file:

```env
GROQ_API_KEY=your_rotated_groq_key
GROQ_MODEL=openai/gpt-oss-20b
LLM_TIMEOUT_SECONDS=60
```

Install backend dependencies and apply database changes before restarting the API:

```powershell
pip install -r requirements.txt
python -m alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

`GROQ_API_KEY` is never sent to the browser. If Groq is configured, new MeetMind AI conversations use the configured Groq model. Existing explicitly configured legacy provider conversations remain selectable only when their provider and key are still configured; MeetMind does not silently switch providers. `GROQ_MODEL` defaults to `openai/gpt-oss-20b`.

## Conversation behavior

Messages are stored in `ai_conversation_messages`. The AI receives the system instruction plus up to the latest 20 messages, bounded to 24,000 characters. User messages persist before the provider call. Client message IDs make retries idempotent. Provider failures return a safe error without exposing stack traces or credentials.

The browser consumes Server-Sent Events from `POST /api/ai/conversations/{id}/messages?stream=true`. The same endpoint preserves its JSON response when `stream` is omitted or false. Stream events are `user`, `delta`, `done`, and `error`. Disconnecting the request stops generation; any generated partial answer is saved.

## Meeting context

Meeting content is never included automatically. The user must select a meeting and enable **Include authorized meeting context**. The backend verifies meeting access and applies the existing visibility rules: unpublished topics and other users' assigned tasks are excluded; transcript text is included only for participant roles that are allowed to view transcripts. Context is bounded before sending to Groq.

## API

All routes require the existing bearer-token authentication:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/ai/providers` | List available providers and models without credentials |
| `GET` | `/api/ai/conversations` | List the signed-in user's conversations |
| `POST` | `/api/ai/conversations` | Create a conversation |
| `PATCH` | `/api/ai/conversations/{id}` | Rename a conversation |
| `DELETE` | `/api/ai/conversations/{id}` | Delete a conversation and its messages |
| `GET` | `/api/ai/conversations/{id}/messages` | Restore conversation history |
| `DELETE` | `/api/ai/conversations/{id}/messages` | Clear conversation messages |
| `POST` | `/api/ai/conversations/{id}/messages` | Send a message; pass `?stream=true` for SSE |

The additive migration `0016_ai_message_idempotency` adds a client request ID for duplicate protection; no new conversation or message tables are created.

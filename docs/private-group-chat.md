# Private and group chat

The authenticated chat module provides private conversations between two users and named group conversations. Conversation membership is checked on every history, read-state, message, and WebSocket request; clients cannot subscribe to conversations they do not belong to.

## Database

Apply the additive migration after deploying the backend:

```powershell
alembic upgrade head
```

Revision `0013_direct_chat` adds `direct_chat_conversations`, `direct_chat_participants`, and `direct_messages`. It does not modify meeting chat or remove existing data. The migration has not been applied automatically.

## API

- `GET /api/chat/users?query=<name-or-email>` searches active users (minimum two characters).
- `GET /api/chat/conversations` lists the signed-in user's conversations.
- `POST /api/chat/conversations` accepts `{"participant_ids":["<user UUID>"],"title":null}`. A named group requires at least two other participants.
- `GET /api/chat/conversations/{id}/messages` returns up to 100 newest messages in chronological order. `limit` and `before` can be used to page history.
- `POST /api/chat/conversations/{id}/messages` accepts `{"content":"..."}` (up to 2,000 characters).
- `POST /api/chat/conversations/{id}/read` records the participant's latest read time.
- `WS /ws/chat/{id}?token=<access token>` delivers persisted messages and typing events. `PING` receives `PONG`.

The WebSocket carries transient typing state only; messages are persisted through the HTTP endpoint before being broadcast. No new environment variables are required.

## Current scope

The browser UI supports text messaging, conversation history, direct and group setup, typing indicators, and reconnect attempts. File/image attachments, presence indicators, and message-level read receipts are not included yet.

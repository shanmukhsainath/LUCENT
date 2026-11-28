# Private and group chat

The authenticated chat module provides private conversations between two users and named group conversations. Conversation membership is checked on every history, read-state, message, and WebSocket request; clients cannot subscribe to conversations they do not belong to.

## Database

Apply the additive migration after deploying the backend:

```powershell
alembic upgrade head
```

Revision `0013_direct_chat` adds `direct_chat_conversations`, `direct_chat_participants`, and `direct_messages`. It does not modify meeting chat or remove existing data. The migration has not been applied automatically.

## API

- `GET /api/chat/users?query=<exact-email-or-username>` searches active users by exact email or username and returns only their public chat profile.
- `POST /api/chat/requests` creates a connection request; `GET /api/chat/requests` lists incoming and outgoing requests; `POST /api/chat/requests/{id}/{accept|reject}` handles incoming requests; `DELETE /api/chat/requests/{id}` cancels an outgoing request.
- `GET /api/chat/connections` lists accepted connections. Direct conversations require an accepted connection; group conversations require every selected person to be an accepted connection.
- `POST|DELETE /api/chat/users/{id}/block` blocks/unblocks a person; `GET /api/chat/blocks` lists the current user's blocks.
- `GET /api/chat/conversations` lists the signed-in user's conversations.
- `POST /api/chat/conversations` accepts `{"participant_ids":["<user UUID>"],"title":null}`. A named group requires at least two other participants.
- `GET /api/chat/conversations/{id}/messages` returns up to 100 newest messages in chronological order. `limit` and `before` can be used to page history.
- `POST /api/chat/conversations/{id}/messages` accepts `{"content":"..."}` (up to 2,000 characters).
- `POST /api/chat/conversations/{id}/read` records the participant's latest read time.
- `PATCH|DELETE /api/chat/conversations/{id}/messages/{message_id}` edits or deletes a message sent by the current user. Replies refer to a message in the same conversation.
- Message attachments are limited to 1 MB and allow PNG, JPEG, GIF, WebP, PDF, and plain text.
- `WS /ws/chat/{id}` authenticates with WebSocket subprotocols `meetmind-chat` and `bearer.<access-token>`. It delivers persisted message, edit, delete, read receipt, delivery, typing, and presence events. `PING` receives `PONG`.

The WebSocket carries transient typing state only; messages are persisted through the HTTP endpoint before being broadcast. No new environment variables are required.

## Current scope

The browser UI supports exact user discovery, connection requests, block controls, direct and group conversations, message editing/deletion/replies, attachments, read/unread counts, typing indicators, presence, and reconnect attempts. The host can create a MeetMind meeting from a private conversation and share its meeting link in chat.

# Private and group chat

Independent messaging reuses `direct_chat_conversations`, `direct_chat_participants`, and `direct_messages`. It stays separate from meeting-linked private chat: the independent inbox lists and notifies only conversations whose `meeting_id` is null.

## Database and migration

Revision `0021_messaging_group_management` incrementally adds group descriptions and member roles, backfills canonical participant pairs for existing direct conversations, and adds a partial unique index to prevent duplicate independent private conversations. It depends on `0020_whiteboard_sharing_meeting_chat`; existing tables and messages are retained.

Apply migrations only against the intended database after reviewing the deployment target:

```powershell
alembic upgrade head
```

The migration has not been applied to the configured remote database as part of this change.

## Authentication and authorization

The API uses the application's authenticated bearer JWT and SQLAlchemy user records. Every search, history, message, membership-management, read-state, and WebSocket request is authenticated. Conversation access is checked against current membership; group settings and membership changes require the admin role. Private conversations are uniquely identified by a canonical pair of users. Blocked users cannot search for or message one another.

This is not Supabase Auth or Supabase Realtime, and no Supabase RLS policies are configured for these SQLAlchemy tables. Authorization is enforced by the application API and WebSocket handlers. Database-level RLS would require a verified mapping between the application's JWT identity and the database role; do not treat frontend checks as a substitute.

## API

- `GET /api/chat/users?query=<partial-email-or-username>` searches active users by case-insensitive email substring or exact username. It requires at least three characters, is rate-limited, and returns at most ten public chat profiles with email and online status.
- `POST /api/chat/conversations` accepts `{"participant_ids":["<user UUID>"],"title":null}` for a private conversation. Repeating the request for the same pair returns the existing independent conversation. A named group requires at least two other participants; the creator is its initial admin.
- `GET /api/chat/conversations` returns the signed-in user's independent conversations, last-message previews, and unread counts.
- `PATCH /api/chat/conversations/{id}` updates group name and/or description (admin only).
- `POST /api/chat/conversations/{id}/members` adds users (admin only).
- `PATCH /api/chat/conversations/{id}/members/{user_id}` changes a member's `admin`/`member` role (admin only).
- `DELETE /api/chat/conversations/{id}/members/{user_id}` removes a member (admin only). The final admin cannot be removed unless another admin remains.
- `POST /api/chat/conversations/{id}/leave` leaves a group. If its sole admin leaves while other members remain, an existing member is promoted.
- `GET /api/chat/conversations/{id}/messages` returns chronological history with `limit` and `before` pagination.
- `POST /api/chat/conversations/{id}/messages` persists a message before broadcasting it. Existing edit, delete, reply, read-state, and attachment endpoints remain available.

## Real-time delivery

The conversation socket `WS /ws/chat/{id}` continues to deliver message, typing, presence, read-receipt, and delivery events for its authorized conversation.

The authenticated user inbox socket `WS /ws/messages` delivers:

- `CONVERSATION_UPSERTED` and `CONVERSATION_REMOVED` for list and membership changes.
- `MESSAGE_CREATED`, `MESSAGE_UPDATED`, and `MESSAGE_DELETED`.
- `READ_RECEIPT`.

Both sockets use the `meetmind-chat` and `bearer.<access-token>` WebSocket subprotocols. The browser reconnects with backoff and reloads conversation lists/history to recover events missed while disconnected. Meeting-linked chat continues to use its existing meeting-scoped delivery path and is not included in the independent inbox.

## UI

The Messages page supports recent/private/group views, email search with debounce, starting direct conversations, group creation, unread counts, message history, and group detail/member controls. Group profile-image upload is not provided because the existing messaging system has no group-avatar storage path. Independent messages do not replace meeting-specific chat.

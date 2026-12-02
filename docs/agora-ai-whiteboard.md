# Agora AI assistant and shared whiteboard

The meeting workspace includes two Agora-backed tools:

- The AI assistant uses Agora Conversational AI Engine and joins the meeting's RTC channel as an audio participant.
- The whiteboard uses Agora Interactive Whiteboard Web SDK. Its room UUID is saved in `meeting_settings`, so all meeting members join the same persisted board.

## Backend configuration

Set these values on the API server. Do not place Agora credentials or the LLM key in browser configuration:

```env
AGORA_APP_ID=
AGORA_APP_CERTIFICATE=
AGORA_CUSTOMER_ID=
AGORA_CUSTOMER_SECRET=
AGORA_WHITEBOARD_APP_IDENTIFIER=
AGORA_WHITEBOARD_ACCESS_KEY=
AGORA_WHITEBOARD_SECRET_KEY=
AGORA_WHITEBOARD_REGION=us-sv
LLM_PROVIDER=openai_compatible
LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

`AGORA_CUSTOMER_ID` and `AGORA_CUSTOMER_SECRET` are the Agora RESTful API credentials required for Conversational AI Engine's documented Basic authentication. `AGORA_APP_CERTIFICATE`, Whiteboard access keys, and `LLM_API_KEY` remain server-side. The Whiteboard App Identifier and room-scoped token are returned to authenticated meeting members; the Whiteboard access and secret keys are never returned.

Enable Conversational AI Engine and Interactive Whiteboard for the Agora project. The AI assistant uses managed Deepgram ASR and MiniMax TTS with the configured OpenAI-compatible LLM BYOK credentials. Agora billing, region availability, and service quotas apply.

## Meeting controls

- The host starts/stops the AI assistant from **More → AI assistant** while the meeting is live. The server broadcasts its state to room members and stops it when the host ends the meeting.
- The assistant subscribes to the host's audio. Agora's current Conversational AI API supports one `remote_rtc_uids` entry, so group audio from other participants is not included in this voice session.
- The host controls **Share whiteboard** from **More → Whiteboard**. Sharing starts off; when enabled, meeting members are notified and can join without reloading. Participant editing and participant downloads are separate host-controlled permissions. Participants are read-only by default; live-stream viewers remain read-only.
- Whiteboard SDK and room tokens are signed server-side with the configured Whiteboard access credentials. Tokens use the meeting's saved room UUID and configured region; the server does not mint a different room per participant.
- Agora synchronizes edits and retains the board when sharing is stopped. Stopping sharing locks room access without deleting the room or clearing its content. The Download menu exports the current Agora scene using the SDK's `screenshotToCanvasAsync` method, with a finite image-load timeout and up to 2× resolution. PNG is exported directly; PDF is a single-page image PDF generated from the same captured image because the installed Web SDK does not provide a direct PDF export API. The host can always download while sharing; participant downloads require the separate host permission. Drawing tools include color/width and undo/redo.
- The connected count reflects members connected to the meeting WebSocket and currently joined to the board, rather than a count of the Agora room's reader/writer roster.
- Meeting public chat persists in the existing `chat_messages` table. Meeting-private chats reuse the existing direct-chat tables and are restricted by the API to active members of that meeting and the conversation. These paths use the application's SQLAlchemy database and API authorization; they do not query Supabase directly or rely on Supabase RLS.

## API

All routes require bearer authentication. Whiteboard access and export checks require active meeting membership; sharing and permission changes are host-only. AI start/stop is also host-only.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/meetings/{id}/agora/ai-agent` | Read whether the assistant is running |
| `POST` | `/api/meetings/{id}/agora/ai-agent` | Start the voice assistant in a live meeting |
| `DELETE` | `/api/meetings/{id}/agora/ai-agent` | Stop the voice assistant |
| `GET` | `/api/meetings/{id}/whiteboard/token` | Create/reuse the room and issue a role-scoped token |
| `GET` | `/api/meetings/{id}/whiteboard/access` | Read sharing/edit/export permissions and connected-member count |
| `GET` | `/api/meetings/{id}/whiteboard/export-access` | Verify membership, sharing state, and export permission before download |
| `PATCH` | `/api/meetings/{id}/whiteboard/sharing` | Host-only share or stop sharing |
| `PATCH` | `/api/meetings/{id}/whiteboard/permissions` | Host-only participant editing and download controls |
| `GET` | `/api/meetings/{id}/chat/participants` | List meeting members for private chat |
| `GET` | `/api/meetings/{id}/chat/private-conversations` | List meeting-private conversations |
| `POST` | `/api/meetings/{id}/chat/private-conversations` | Create or reuse a meeting-private conversation |

Apply additive Alembic migrations `0020_whiteboard_sharing_meeting_chat`, `0021_messaging_group_management`, and `0022_whiteboard_export_permission` before deploying the complete current schema. Migration `0022` adds a participant-export permission to `meeting_settings`, defaulting to disabled for existing meetings; it does not change board contents.

The meeting WebSocket receives `WHITEBOARD_ACCESS_UPDATED`, `WHITEBOARD_PRESENCE_UPDATED`, and `PRIVATE_CHAT_MESSAGE` updates. Clients send `WHITEBOARD_PRESENCE` when entering or leaving the board. Existing public-chat message broadcasts remain in place.

## Validation notes

Automated tests cover server-side agent request construction, Whiteboard reader/writer token roles and signatures, and chat membership checks. A real Agora project with the listed features and credentials plus multiple authenticated users is required to validate board collaboration, access revocation, provider behavior, and chat delivery end to end.

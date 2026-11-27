# Agora AI assistant and shared whiteboard

The meeting workspace includes two Agora-backed tools:

- The AI assistant uses Agora Conversational AI Engine and joins the meeting's RTC channel as an audio participant.
- The whiteboard uses Agora Interactive Whiteboard Web SDK. Its room UUID is saved in `meeting_settings`, so participants rejoin the same persisted board.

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
- Participants open **More → Whiteboard** to join the shared board. Meeting hosts and participants with publishing roles can draw; live-stream viewers receive read-only access.
- Agora synchronizes edits and retains the board under the meeting's saved Whiteboard room UUID. Available controls include drawing tools, color/width, undo/redo, clear page, and PNG export of the current page.

## API

All routes require bearer authentication and an active meeting membership, except AI start/stop, which are host-only.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/meetings/{id}/agora/ai-agent` | Read whether the assistant is running |
| `POST` | `/api/meetings/{id}/agora/ai-agent` | Start the voice assistant in a live meeting |
| `DELETE` | `/api/meetings/{id}/agora/ai-agent` | Stop the voice assistant |
| `GET` | `/api/meetings/{id}/whiteboard/token` | Create/reuse the room and issue a role-scoped token |

No schema migration is required; the persisted Agora room and agent fields are already part of `meeting_settings`.

## Validation notes

Automated tests cover server-side agent request construction, Whiteboard read-only token issuance, and membership rejection. A real Agora project with the listed features and credentials is required to validate audio, board collaboration, region behavior, and provider limits end to end.

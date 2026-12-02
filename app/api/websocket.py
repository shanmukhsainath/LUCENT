import json
import asyncio
import logging
import base64
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import decode_access_token, websocket_access_token
from app.database.session import SessionLocal, get_db
from app.database.config import settings as app_settings
from app.models import MEETING_CONTROLLER_ROLES, ChatMessage, Meeting, MeetingSettings, Participant, ParticipantRole, Transcript, User
from app.realtime.manager import manager
from app.services.meeting_task_detection import enqueue_task_detection
from app.services.sarvam_speech import SARVAM_LANGUAGES, sarvam_language_code, translate_speech
websocket_router = APIRouter(tags=["realtime"])
logger = logging.getLogger(__name__)
MAX_AUDIO_CHUNK_BYTES = 16_000


async def deliver_movie_caption(meeting_id: UUID, payload: dict, *, final: bool) -> None:
    """Broadcast original-language captions without consulting viewer preferences."""
    text = str(payload.get("text") or "").strip()
    if not text:
        return
    recipients: list[UUID] = []
    for user_id in manager.connected_users(meeting_id):
        state = manager.get_user_media_state(meeting_id, user_id)
        if state and state.captions_enabled:
            recipients.append(user_id)
    if not recipients:
        return

    caption = {**payload, "original": text, "text": text, "final": final}
    for user_id in recipients:
        await manager.send_to_user(meeting_id, user_id, {"type": "MOVIE_CAPTION", "payload": caption})


def authenticated_user_from_token(token: str, db: Session) -> User | None:
    try:
        user_id = decode_access_token(token)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
    user = db.get(User, user_id)
    return user if user and user.is_active else None


def user_can_access_meeting(meeting_id: UUID, user_id: UUID, db: Session) -> bool:
    return db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == user_id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    ) is not None


def user_label(user: User) -> dict[str, str]:
    return {"user_id": str(user.id), "name": user.name}


def participant_presence(meeting_id: UUID, user_id: UUID, db: Session) -> dict:
    user = db.get(User, user_id)
    role = participant_role(meeting_id, user_id, db)
    state = manager.get_user_media_state(meeting_id, user_id)
    return {
        **user_label(user),
        "audio_enabled": bool(state and state.audio_enabled),
        "video_enabled": bool(state and state.video_enabled),
        "role": role.value if role else None,
    }


def participant_role(meeting_id: UUID, user_id: UUID, db: Session) -> ParticipantRole | None:
    return db.scalar(
        select(Participant.role).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == user_id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )


def meeting_settings(meeting_id: UUID, db: Session) -> MeetingSettings | None:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        return None
    settings = db.scalar(select(MeetingSettings).where(MeetingSettings.meeting_id == meeting_id))
    if settings is None:
        settings = MeetingSettings(meeting_id=meeting_id)
        db.add(settings)
        db.commit()
    else:
        db.refresh(settings)
    return settings


def state_satisfies_settings(settings: MeetingSettings, audio_enabled: bool, video_enabled: bool) -> bool:
    return (
        (not settings.camera_required or video_enabled)
        and (not settings.microphone_required or audio_enabled)
    )


@websocket_router.websocket("/ws/meetings/{meeting_id}")
async def meeting_websocket(websocket: WebSocket, meeting_id: UUID) -> None:
    token = websocket_access_token(websocket, "meetmind")
    if not token:
        await websocket.close(code=4401, reason="Authentication required")
        return

    db = next(get_db())
    user = authenticated_user_from_token(token, db)
    if user is None or not user_can_access_meeting(meeting_id, user.id, db):
        db.close()
        await websocket.close(code=4403, reason="Meeting access denied")
        return

    meeting = db.get(Meeting, meeting_id)
    role = participant_role(meeting_id, user.id, db)
    settings = meeting_settings(meeting_id, db)
    if meeting is None or settings is None or role is None:
        db.close()
        await websocket.close(code=4403, reason="Meeting access denied")
        return
    exempt = role in MEETING_CONTROLLER_ROLES or role == ParticipantRole.viewer
    admitted = exempt or state_satisfies_settings(settings, False, False)
    existing_users = [connected_user_id for connected_user_id in manager.connected_users(meeting_id) if connected_user_id != user.id]
    await manager.connect(meeting_id, user.id, websocket, admitted=admitted,
                          captions_enabled=False,
                          subprotocol="meetmind")
    if not app_settings.speech_enabled:
        await manager.send_error(websocket, "SPEECH_DISABLED", "Live captions are disabled on the API server.")
    logger.info(
        "Meeting WebSocket joined: meeting_id=%s user_id=%s admitted=%s roster_size=%s",
        meeting_id,
        user.id,
        admitted,
        len(existing_users),
    )
    await websocket.send_json({"type": "MEETING_SETTINGS_UPDATED", "payload": {
        "camera_required": settings.camera_required,
        "microphone_required": settings.microphone_required,
        "allow_camera_toggle": settings.allow_camera_toggle,
        "allow_microphone_toggle": settings.allow_microphone_toggle,
        "auto_task_detection": settings.auto_task_detection,
        "speech_source_language": settings.speech_source_language,
        "speech_target_language": settings.speech_target_language,
    }})
    if admitted:
        await manager.broadcast(
            meeting_id,
            {"type": "PARTICIPANT_JOINED", "payload": {**participant_presence(meeting_id, user.id, db), "at": datetime.now(timezone.utc).isoformat()}},
            exclude=websocket,
        )
    await websocket.send_json(
        {
            "type": "PARTICIPANT_ROSTER",
            "payload": {"participants": [participant_presence(meeting_id, connected_user_id, db) for connected_user_id in existing_users]},
        }
    )
    if app_settings.speech_enabled and not app_settings.sarvam_api_key:
        await manager.send_error(websocket, "SARVAM_NOT_CONFIGURED", "Live speech is enabled but the Sarvam API key is missing.")
    speech_queue: asyncio.Queue = asyncio.Queue(maxsize=64)
    sarvam_client = None
    worker_db = SessionLocal() if app_settings.speech_enabled and app_settings.sarvam_api_key else None
    is_connected = True
    initial_source = (settings.speech_source_language or "en").lower()
    initial_target = (settings.speech_target_language or initial_source).lower()
    speech_preferences = {
        "source": initial_source if initial_source in SARVAM_LANGUAGES else "en",
        "target": initial_target if initial_target in SARVAM_LANGUAGES else "en",
    }
    next_sequence = (db.scalar(select(func.coalesce(func.max(Transcript.sequence_number), -1) + 1).where(Transcript.meeting_id == meeting_id)) or 0)
    revisions: dict[int, int] = {}
    last_translation_at: dict[int, float] = {}
    utterance_languages: dict[int, str] = {}
    speech_active = False

    async def publish_transcript(event, final: bool) -> None:
        nonlocal next_sequence
        text = str(getattr(event, "text", "") or "").strip()
        utterance_id = int(getattr(event, "utterance_idx", 0) or 0)
        if not text:
            return
        source = utterance_languages.setdefault(utterance_id, speech_preferences["source"])
        target = speech_preferences["target"]
        now = datetime.now(timezone.utc)
        moment = asyncio.get_running_loop().time()
        if not final and source != target and moment - last_translation_at.get(utterance_id, 0) < 1:
            return
        try:
            translated = await translate_speech(sarvam_client, text, source, target)
            last_translation_at[utterance_id] = moment
        except Exception:
            logger.exception("Sarvam translation failed: meeting_id=%s", meeting_id)
            await manager.send_error(websocket, "TRANSLATION_ERROR", "Sarvam could not translate this speech segment.")
            translated, target = text, source
        revisions[utterance_id] = revisions.get(utterance_id, 0) + 1
        payload = {"utterance_id": utterance_id, "caption_revision": revisions[utterance_id], "sequence_number": next_sequence,
                   "speaker": user.name, "speaker_id": str(user.id), "text": translated, "original_text": text,
                   "timestamp": now.isoformat(), "language": source, "target_language": target,
                   "confidence": getattr(event, "confidence", None)}
        if not final:
            asyncio.create_task(deliver_movie_caption(meeting_id, payload, final=False))
            for participant_id in manager.connected_users(meeting_id):
                await manager.send_to_user(meeting_id, participant_id, {"type": "TRANSCRIPT_INTERIM", "payload": {**payload, "is_interim": True}})
            return
        duration = max(0.0, float(getattr(event, "end_s", 0) or 0) - float(getattr(event, "start_s", 0) or 0))
        transcript = Transcript(meeting_id=meeting_id, speaker_id=user.id, content=translated, original_content=text,
                                language=source, target_language=target, sequence_number=next_sequence,
                                started_at=now-timedelta(seconds=duration), ended_at=now, confidence=getattr(event, "confidence", None))
        next_sequence += 1
        worker_db.add(transcript); worker_db.commit()
        payload["transcript_id"] = str(transcript.id)
        msg = {"type":"TRANSCRIPT", "payload":payload, "sender":user_label(user), "at":now.isoformat()}
        for participant_id in manager.connected_users(meeting_id):
            await manager.send_to_user(meeting_id, participant_id, msg)
        asyncio.create_task(deliver_movie_caption(meeting_id, payload, final=True))
        revisions.pop(utterance_id, None); utterance_languages.pop(utterance_id, None); last_translation_at.pop(utterance_id, None)
        enqueue_task_detection(transcript.id)

    async def run_sarvam() -> None:
        nonlocal sarvam_client
        from sarvamai import AsyncSarvamAI, RealtimeAudioInput, RealtimeConfigUpdate, RealtimeEnd, RealtimeSpeechEnd, RealtimeSpeechStart
        try:
            sarvam_client = AsyncSarvamAI(api_subscription_key=app_settings.sarvam_api_key)
            async with sarvam_client.speech_to_text_realtime_streaming.connect(
                language_code=sarvam_language_code(speech_preferences["source"]), model="saaras:v4", stream_type="fast",
                mode="transcribe", endpointing="manual", encoding="linear16", sample_rate="16000") as sarvam:
                if is_connected:
                    await websocket.send_json({
                        "type": "SPEECH_READY",
                        "payload": {"message": "Sarvam is connected; enable your microphone to start captions."},
                    })
                async def sender():
                    while True:
                        kind, data = await speech_queue.get()
                        if kind == "start": await sarvam.send_realtime_speech_start(RealtimeSpeechStart())
                        elif kind == "audio": await sarvam.send_realtime_audio_input(RealtimeAudioInput(audio=base64.b64encode(data).decode("ascii")))
                        elif kind == "speech_end": await sarvam.send_realtime_speech_end(RealtimeSpeechEnd())
                        elif kind == "config": await sarvam.send_realtime_config_update(RealtimeConfigUpdate(language_code=sarvam_language_code(data)))
                        elif kind == "end": await sarvam.send_realtime_end(RealtimeEnd()); return
                send_task = asyncio.create_task(sender())
                try:
                    async for event in sarvam:
                        if event.event == "transcript.partial": await publish_transcript(event, False)
                        elif event.event == "transcript.final": await publish_transcript(event, True)
                        elif event.event == "error":
                            logger.error("Sarvam realtime error meeting=%s: %s", meeting_id, getattr(event, "error", "unknown"))
                            if is_connected: await manager.send_error(websocket, "SARVAM_ERROR", "Sarvam speech recognition returned an error.")
                finally:
                    send_task.cancel()
                    try: await send_task
                    except asyncio.CancelledError: pass
        except asyncio.CancelledError: raise
        except Exception:
            logger.exception("Sarvam realtime connection failed: meeting_id=%s", meeting_id)
            if is_connected: await manager.send_error(websocket, "SARVAM_ERROR", "Could not connect to Sarvam speech recognition. Check the API key and network.")
        finally:
            if worker_db is not None:
                worker_db.close()

    speech_worker = asyncio.create_task(run_sarvam()) if app_settings.speech_enabled and app_settings.sarvam_api_key else None

    async def finish_speech() -> None:
        nonlocal speech_active
        if speech_active:
            try: speech_queue.put_nowait(("speech_end", None))
            except asyncio.QueueFull: pass
            speech_active = False

    async def process_audio_chunk(audio: bytes) -> None:
        nonlocal speech_active
        if not app_settings.speech_enabled or not app_settings.sarvam_api_key: return
        current_settings = db.get(MeetingSettings, settings.id)
        if current_settings is not None:
            db.refresh(current_settings)
            shared_source = (current_settings.speech_source_language or "en").lower()
            shared_target = (current_settings.speech_target_language or shared_source).lower()
            if shared_source != speech_preferences["source"]:
                speech_preferences["source"] = shared_source
                try: speech_queue.put_nowait(("config", shared_source))
                except asyncio.QueueFull: pass
            speech_preferences["target"] = shared_target
        state = manager.get_media_state(websocket)
        if state is None or not state.audio_enabled:
            await finish_speech(); return
        if not audio or len(audio) % 2 or len(audio) > 16000:
            await manager.send_error(websocket, "INVALID_AUDIO", "Expected up to 500 ms of 16 kHz mono PCM int16 audio."); return
        if not speech_active:
            try: speech_queue.put_nowait(("start", None)); speech_active = True
            except asyncio.QueueFull: return
        try: speech_queue.put_nowait(("audio", audio))
        except asyncio.QueueFull: logger.warning("Dropping overloaded Sarvam audio chunk meeting=%s", meeting_id)

    async def handle_audio_silence() -> None: await finish_speech()
    async def handle_audio_reset() -> None: await finish_speech()

    try:
        while True:
            raw_message = await websocket.receive()
            if raw_message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            if raw_message.get("bytes") is not None:
                await process_audio_chunk(raw_message["bytes"])
                continue
            if raw_message.get("text") is None:
                continue
            try:
                message = json.loads(raw_message["text"])
            except ValueError:
                await manager.send_error(websocket, "INVALID_JSON", "Messages must be valid JSON.")
                continue

            message_type = message.get("type")
            if message_type == "CAPTION_PREFERENCE":
                payload = message.get("payload") or {}
                enabled = payload.get("enabled")
                if not isinstance(enabled, bool):
                    await manager.send_error(websocket, "INVALID_CAPTION_PREFERENCE", "Caption preference must be enabled or disabled.")
                    continue
                manager.update_caption_preference(websocket, enabled)
                await websocket.send_json({"type": "CAPTION_PREFERENCE_UPDATED", "payload": {"enabled": enabled}})
                continue
            if message_type == "SPEECH_LANGUAGE_PREFERENCE":
                payload = message.get("payload") or {}
                source_language = str(payload.get("source_language") or "").lower()
                target_language = str(payload.get("target_language") or "").lower()
                if source_language not in SARVAM_LANGUAGES or target_language not in SARVAM_LANGUAGES:
                    await manager.send_error(websocket, "INVALID_SPEECH_LANGUAGE", "Choose supported spoken and transcript languages.")
                    continue
                settings = meeting_settings(meeting_id, db)
                if settings is None:
                    await manager.send_error(websocket, "MEETING_UNAVAILABLE", "Meeting settings are unavailable.")
                    continue
                settings.speech_source_language = source_language
                settings.speech_target_language = target_language
                db.commit()
                db.refresh(settings)
                speech_preferences["source"], speech_preferences["target"] = source_language, target_language
                try: speech_queue.put_nowait(("config", source_language))
                except asyncio.QueueFull: await manager.send_error(websocket, "SPEECH_BUSY", "Speech language update is busy; try again.")
                await manager.broadcast(meeting_id, {"type": "MEETING_SETTINGS_UPDATED", "payload": {
                    "camera_required": settings.camera_required,
                    "microphone_required": settings.microphone_required,
                    "allow_camera_toggle": settings.allow_camera_toggle,
                    "allow_microphone_toggle": settings.allow_microphone_toggle,
                    "auto_task_detection": settings.auto_task_detection,
                    "speech_source_language": settings.speech_source_language,
                    "speech_target_language": settings.speech_target_language,
                }})
                continue
            if message_type == "AUDIO_SILENCE":
                state = manager.get_media_state(websocket)
                if state is not None and state.audio_enabled:
                    await handle_audio_silence()
                else:
                    await handle_audio_reset()
                continue
            if message_type == "AUDIO_RESET":
                await handle_audio_reset()
                continue
            if message_type == "PING":
                await websocket.send_json({"type": "PONG", "payload": {"at": datetime.now(timezone.utc).isoformat()}})
                continue
            if message_type in {"OFFER", "ANSWER", "ICE_CANDIDATE"}:
                sender_state = manager.get_media_state(websocket)
                if sender_state is None or not sender_state.admitted:
                    await manager.send_error(websocket, "NOT_ADMITTED", "Enable the required media before exchanging signaling.")
                    continue
                payload = message.get("payload") or {}
                target_user_id = payload.get("target_user_id")
                if not target_user_id:
                    await manager.send_error(websocket, "MISSING_TARGET", "A target participant is required.")
                    continue
                try:
                    target_id = UUID(target_user_id)
                except (ValueError, TypeError):
                    await manager.send_error(websocket, "INVALID_TARGET", "The target participant ID is invalid.")
                    continue
                if target_id == user.id or not user_can_access_meeting(meeting_id, target_id, db):
                    await manager.send_error(websocket, "INVALID_TARGET", "The target participant is not in this meeting.")
                    continue
                if not manager.is_admitted(meeting_id, target_id):
                    await manager.send_error(websocket, "NOT_ADMITTED", "The target participant has not enabled the required media.")
                    continue
                delivered = await manager.send_to_user(
                    meeting_id,
                    target_id,
                    {
                        "type": message_type,
                        "payload": {**payload, "sender_user_id": str(user.id), "sender_name": user.name},
                    },
                    admitted_only=True,
                )
                logger.info(
                    "Meeting signaling relayed: meeting_id=%s type=%s sender_id=%s target_id=%s delivered=%s",
                    meeting_id,
                    message_type,
                    user.id,
                    target_id,
                    delivered,
                )
                if not delivered:
                    await manager.send_error(websocket, "TARGET_UNAVAILABLE", "The target participant is not connected.")
                continue
            if message_type == "MEDIA_STATE":
                role = participant_role(meeting_id, user.id, db)
                if role == ParticipantRole.viewer:
                    await manager.send_error(websocket, "FORBIDDEN_MESSAGE", "Viewers cannot send media state.")
                    continue
                payload = message.get("payload") or {}
                if not isinstance(payload.get("audio_enabled"), bool) or not isinstance(payload.get("video_enabled"), bool):
                    await manager.send_error(websocket, "INVALID_MEDIA_STATE", "Media state must contain boolean audio_enabled and video_enabled values.")
                    continue
                state = manager.get_media_state(websocket)
                if state is None:
                    await manager.send_error(websocket, "NOT_ADMITTED", "This connection is not admitted.")
                    continue
                settings = meeting_settings(meeting_id, db)
                if settings is None:
                    await manager.send_error(websocket, "MEETING_UNAVAILABLE", "Meeting settings are unavailable.")
                    continue
                next_audio = payload["audio_enabled"]
                next_video = payload["video_enabled"]
                if role not in MEETING_CONTROLLER_ROLES:
                    denied = (
                        (state.video_enabled and not next_video and not settings.allow_camera_toggle)
                        or (state.audio_enabled and not next_audio and not settings.allow_microphone_toggle)
                        or (settings.camera_required and not next_video)
                        or (settings.microphone_required and not next_audio)
                    )
                    if denied:
                        server_state = {
                            "audio_enabled": state.audio_enabled,
                            "video_enabled": state.video_enabled,
                            "user_id": str(user.id),
                        }
                        await manager.send_error(websocket, "MEDIA_TOGGLE_NOT_ALLOWED", "The current meeting settings do not allow that media change.")
                        await websocket.send_json({"type": "MEDIA_STATE_REJECTED", "payload": server_state})
                        continue
                was_admitted = state.admitted
                manager.update_media_state(
                    websocket,
                    admitted=(
                        True if was_admitted or role in MEETING_CONTROLLER_ROLES or role == ParticipantRole.viewer
                        or state_satisfies_settings(settings, next_audio, next_video) else False
                    ),
                    audio_enabled=next_audio,
                    video_enabled=next_video,
                )
                if not next_audio:
                    await handle_audio_reset()
                if not was_admitted and state.admitted:
                    await manager.broadcast(
                        meeting_id,
                        {"type": "PARTICIPANT_JOINED", "payload": {**participant_presence(meeting_id, user.id, db), "at": datetime.now(timezone.utc).isoformat()}},
                        exclude=websocket,
                    )
                    admitted_roster = [connected_user_id for connected_user_id in manager.connected_users(meeting_id) if connected_user_id != user.id]
                    await websocket.send_json({"type": "PARTICIPANT_ROSTER", "payload": {
                        "participants": [participant_presence(meeting_id, connected_user_id, db) for connected_user_id in admitted_roster],
                    }})
                if not state.admitted:
                    continue
                await manager.broadcast(
                    meeting_id,
                    {
                        "type": message_type,
                        "payload": {
                            "audio_enabled": next_audio,
                            "video_enabled": next_video,
                            "user_id": str(user.id),
                        },
                        "sender": user_label(user),
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                    exclude=websocket,
                )
                continue
            if message_type == "REACTION":
                if (
                    participant_role(meeting_id, user.id, db) == ParticipantRole.viewer
                    and meeting.meeting_type != "broadcast"
                ):
                    await manager.send_error(websocket, "FORBIDDEN_MESSAGE", "Viewers cannot send reactions.")
                    continue
                reaction = (message.get("payload") or {}).get("reaction")
                if reaction not in {"👍", "👏", "❤️", "🎉", "😂", "❓"}:
                    await manager.send_error(websocket, "INVALID_REACTION", "Unsupported reaction.")
                    continue
                await manager.broadcast(
                    meeting_id,
                    {
                        "type": "REACTION",
                        "payload": {"reaction": reaction},
                        "sender": user_label(user),
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                continue
            if message_type == "WHITEBOARD_PRESENCE":
                connected = (message.get("payload") or {}).get("connected")
                if not isinstance(connected, bool):
                    await manager.send_error(
                        websocket,
                        "INVALID_WHITEBOARD_PRESENCE",
                        "Whiteboard presence must be a boolean.",
                    )
                    continue
                active_member = db.scalar(
                    select(Participant.id).where(
                        Participant.meeting_id == meeting_id,
                        Participant.user_id == user.id,
                        Participant.left_at.is_(None),
                        Participant.access_revoked.is_(False),
                    )
                )
                current_settings = meeting_settings(meeting_id, db)
                if connected and (active_member is None or not current_settings.agora_whiteboard_shared):
                    await manager.send_error(
                        websocket,
                        "WHITEBOARD_NOT_SHARED",
                        "The host is not sharing the whiteboard.",
                    )
                    continue
                participant_count = manager.set_whiteboard_presence(meeting_id, user.id, connected)
                await manager.broadcast(
                    meeting_id,
                    {
                        "type": "WHITEBOARD_PRESENCE_UPDATED",
                        "payload": {"connected_count": participant_count},
                    },
                )
                continue
            if message_type == "CHAT_MESSAGE":
                content = (message.get("payload") or {}).get("content")
                if not isinstance(content, str):
                    await manager.send_error(websocket, "INVALID_CHAT_MESSAGE", "Chat content must be text.")
                    continue
                content = content.strip()
                if not content:
                    await manager.send_error(websocket, "INVALID_CHAT_MESSAGE", "Chat content cannot be empty.")
                    continue
                if len(content) > 2000:
                    await manager.send_error(websocket, "INVALID_CHAT_MESSAGE", "Chat content must be 2000 characters or fewer.")
                    continue
                chat_message = ChatMessage(meeting_id=meeting_id, sender_id=user.id, content=content)
                db.add(chat_message)
                db.commit()
                db.refresh(chat_message)
                await manager.broadcast(
                    meeting_id,
                    {
                        "type": "CHAT_MESSAGE",
                        "payload": {
                            "id": str(chat_message.id),
                            "meeting_id": str(meeting_id),
                            "sender_id": str(user.id),
                            "sender_name": user.name,
                            "sender_profile_picture_url": user.profile_picture_url,
                            "content": content,
                            "created_at": chat_message.created_at.isoformat(),
                        },
                        "sender": user_label(user),
                        "at": chat_message.created_at.isoformat(),
                    },
                )
                continue
            if message_type in {"TRANSCRIPT", "TRANSCRIPT_INTERIM", "MOVIE_CAPTION", "TASK_DETECTED", "TASK_CREATED", "BOOKMARK", "NOTIFICATION"}:
                await manager.send_error(websocket, "FORBIDDEN_MESSAGE", f"Clients cannot send {message_type} messages.")
                continue
            if message_type == "MEETING_EVENT":
                payload = message.get("payload") or {}
                event_name = payload.get("name")
                allowed = event_name in {"question-created", "question-answered"}
                if event_name == "question-timer-started":
                    allowed = participant_role(meeting_id, user.id, db) in MEETING_CONTROLLER_ROLES
                if event_name == "screen-share-state":
                    role = participant_role(meeting_id, user.id, db)
                    allowed = role is not None and role != ParticipantRole.viewer and isinstance(payload.get("active"), bool)
                if not allowed:
                    await manager.send_error(websocket, "FORBIDDEN_MESSAGE", "This meeting event is not allowed for your account.")
                    continue
                # Temporary allow-list until the server-authoritative event system is implemented.
                await manager.broadcast(
                    meeting_id,
                    {
                        "type": message_type,
                        "payload": message.get("payload", {}),
                        "sender": user_label(user),
                        "at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                continue
            await manager.send_error(websocket, "UNKNOWN_MESSAGE_TYPE", f"Unsupported message type: {message_type}")
    except WebSocketDisconnect:
        pass
    finally:
        await finish_speech()
        is_connected = False
        if speech_worker is not None:
            try: speech_queue.put_nowait(("end", None))
            except asyncio.QueueFull: speech_worker.cancel()
            try: await asyncio.wait_for(speech_worker, timeout=3)
            except (asyncio.CancelledError, asyncio.TimeoutError): speech_worker.cancel()
            except Exception: logger.exception("Sarvam worker shutdown failed: meeting_id=%s", meeting_id)
        connection_state = manager.get_media_state(websocket)
        was_admitted = bool(connection_state and connection_state.admitted)
        was_connected = manager.disconnect(meeting_id, user.id, websocket)
        if was_connected:
            logger.info("Meeting WebSocket left: meeting_id=%s user_id=%s", meeting_id, user.id)
            participant_count = manager.set_whiteboard_presence(meeting_id, user.id, False)
            await manager.broadcast(
                meeting_id,
                {
                    "type": "WHITEBOARD_PRESENCE_UPDATED",
                    "payload": {"connected_count": participant_count},
                },
            )
        db.close()
        if was_connected and was_admitted:
            await manager.broadcast(
                meeting_id,
                {"type": "PARTICIPANT_LEFT", "payload": {**user_label(user), "at": datetime.now(timezone.utc).isoformat()}},
            )

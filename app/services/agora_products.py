import base64
import logging
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.config import settings
from app.models import MEETING_CONTROLLER_ROLES, Meeting, MeetingSettings, Participant, ParticipantRole
from app.services.agora_tokens import (
    build_chat_app_token,
    build_chat_user_token,
    build_rtc_token,
)


logger = logging.getLogger(__name__)


class AgoraIntegrationError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _meeting_settings(meeting: Meeting, db: Session) -> MeetingSettings:
    row = db.scalar(
        select(MeetingSettings)
        .where(MeetingSettings.meeting_id == meeting.id)
        .with_for_update()
    )
    if row is None:
        row = MeetingSettings(meeting_id=meeting.id)
        db.add(row)
        db.flush()
    return row


def _chat_credentials() -> tuple[str, str, str, str]:
    app_id = settings.agora_chat_app_id or settings.agora_app_id
    app_certificate = settings.agora_chat_app_certificate or settings.agora_app_certificate
    if not settings.agora_chat_app_key or not settings.agora_chat_api_base_url:
        raise AgoraIntegrationError(
            "Agora Chat is not configured. Set AGORA_CHAT_APP_KEY and AGORA_CHAT_API_BASE_URL.",
            503,
        )
    if not app_id or not app_certificate:
        raise AgoraIntegrationError(
            "Agora Chat token signing is not configured. Set AGORA_APP_ID and AGORA_APP_CERTIFICATE, "
            "or the AGORA_CHAT_APP_ID and AGORA_CHAT_APP_CERTIFICATE overrides.",
            503,
        )
    base_url = settings.agora_chat_api_base_url.rstrip("/")
    if not base_url.startswith("https://"):
        raise AgoraIntegrationError("AGORA_CHAT_API_BASE_URL must use HTTPS.", 503)
    return settings.agora_chat_app_key, app_id, app_certificate, base_url


def _chat_token(app_id: str, app_certificate: str, user_id: str, *, app: bool = False) -> str:
    try:
        if app:
            return build_chat_app_token(app_id, app_certificate)
        return build_chat_user_token(app_id, app_certificate, user_id)
    except ValueError as error:
        raise AgoraIntegrationError(f"Agora Chat token configuration is invalid: {error}", 503) from error


def _require_whiteboard() -> tuple[str, str, str]:
    if not (
        settings.agora_whiteboard_app_identifier
        and settings.agora_whiteboard_access_key
        and settings.agora_whiteboard_secret_key
    ):
        raise AgoraIntegrationError(
            "Interactive Whiteboard is not configured. Set AGORA_WHITEBOARD_APP_IDENTIFIER, "
            "AGORA_WHITEBOARD_ACCESS_KEY, and AGORA_WHITEBOARD_SECRET_KEY.",
            503,
        )
    if settings.agora_whiteboard_region not in {"us-sv", "sg", "in-mum", "eu", "cn-hz"}:
        raise AgoraIntegrationError("AGORA_WHITEBOARD_REGION is not a supported Whiteboard region.", 503)
    return (
        settings.agora_whiteboard_app_identifier,
        settings.agora_whiteboard_access_key,
        settings.agora_whiteboard_secret_key,
    )


def _require_core_agora() -> tuple[str, str]:
    if not settings.agora_app_id or not settings.agora_app_certificate:
        raise AgoraIntegrationError(
            "Agora is not configured. Set AGORA_APP_ID and AGORA_APP_CERTIFICATE on the API server.",
            503,
        )
    return settings.agora_app_id, settings.agora_app_certificate


async def _json_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    service: str,
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    successful_statuses: tuple[int, ...] = (200, 201),
) -> object:
    try:
        response = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as error:
        logger.exception("Agora request failed: service=%s", service)
        raise AgoraIntegrationError(f"Could not connect to Agora {service}.") from error
    if response.status_code not in successful_statuses:
        logger.warning("Agora request rejected: service=%s status=%s", service, response.status_code)
        raise AgoraIntegrationError(f"Agora {service} rejected the request (HTTP {response.status_code}).")
    if response.status_code == 204:
        return None
    try:
        return response.json()
    except ValueError as error:
        raise AgoraIntegrationError(f"Agora {service} returned an invalid response.") from error


def _token_from_response(payload: object, service: str) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        value = payload.get("body")
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            for key in ("token", "uuid", "id"):
                if isinstance(value.get(key), str):
                    return value[key]
    raise AgoraIntegrationError(f"Agora {service} returned an invalid response.")


async def _whiteboard_sdk_token() -> str:
    _require_whiteboard()
    async with httpx.AsyncClient(timeout=15) as client:
        payload = await _json_request(
            client,
            "POST",
            "https://api.netless.link/v5/tokens/teams",
            service="Whiteboard",
            headers={"region": settings.agora_whiteboard_region},
            json_body={
                "accessKey": settings.agora_whiteboard_access_key,
                "secretAccessKey": settings.agora_whiteboard_secret_key,
                "lifespan": 3600000,
                "role": "admin",
            },
            successful_statuses=(201,),
        )
    return _token_from_response(payload, "Whiteboard SDK token")


async def issue_rtm_token(user_id: UUID) -> str:
    app_id, app_certificate = _require_core_agora()
    try:
        from app.services.agora_tokens import build_rtm_token

        return build_rtm_token(app_id, app_certificate, str(user_id))
    except ValueError as error:
        raise AgoraIntegrationError(f"Agora Signaling token configuration is invalid: {error}", 503) from error


async def issue_chat_credentials(meeting: Meeting, user_id: UUID, db: Session) -> dict[str, str]:
    app_key, app_id, app_certificate, base_url = _chat_credentials()
    row = _meeting_settings(meeting, db)
    username = user_id.hex
    app_token = _chat_token(app_id, app_certificate, username, app=True)
    headers = {
        "Authorization": f"Bearer {app_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            response = await client.post(f"{base_url}/users", headers=headers, json={"username": username})
        except httpx.HTTPError as error:
            logger.exception("Agora request failed: service=Chat user registration")
            raise AgoraIntegrationError("Could not connect to Agora Chat user registration.") from error
        if response.status_code not in (200, 201):
            try:
                existing = await client.get(f"{base_url}/users/{username}", headers=headers)
            except httpx.HTTPError as error:
                logger.exception("Agora request failed: service=Chat user lookup")
                raise AgoraIntegrationError("Could not verify the Agora Chat user.") from error
            if existing.status_code != 200:
                logger.warning(
                    "Agora Chat user registration rejected: status=%s lookup_status=%s",
                    response.status_code,
                    existing.status_code,
                )
                raise AgoraIntegrationError(
                    f"Agora Chat user registration failed (HTTP {response.status_code})."
                )

        if not row.agora_chat_room_id:
            room_payload = await _json_request(
                client,
                "POST",
                f"{base_url}/chatrooms",
                service="Chat room creation",
                headers=headers,
                json_body={
                    "name": meeting.title[:128],
                    "description": (meeting.description or "MeetMind meeting chat")[:512],
                    "maxusers": 1000,
                    "owner": username,
                },
            )
            room = room_payload.get("data") if isinstance(room_payload, dict) else None
            room_id = room.get("id") if isinstance(room, dict) else None
            if not isinstance(room_id, str):
                raise AgoraIntegrationError("Agora Chat did not return a room ID.")
            row.agora_chat_room_id = room_id
            db.commit()
        user_token = _chat_token(app_id, app_certificate, username)

    return {
        "app_key": app_key,
        "username": username,
        "token": user_token,
        "room_id": row.agora_chat_room_id,
    }


async def issue_whiteboard_credentials(meeting: Meeting, user_id: UUID, db: Session) -> dict[str, str | bool]:
    app_identifier, _, _ = _require_whiteboard()
    row = _meeting_settings(meeting, db)
    async with httpx.AsyncClient(timeout=20) as client:
        sdk_token = await _whiteboard_sdk_token()
        if not row.agora_whiteboard_uuid:
            room_payload = await _json_request(
                client,
                "POST",
                "https://api.netless.link/v5/rooms",
                service="Whiteboard room creation",
                headers={"token": sdk_token, "region": settings.agora_whiteboard_region},
                json_body={"isRecord": False},
                successful_statuses=(201,),
            )
            room_uuid = room_payload.get("uuid") if isinstance(room_payload, dict) else None
            if not isinstance(room_uuid, str):
                raise AgoraIntegrationError("Agora Whiteboard did not return a room UUID.")
            row.agora_whiteboard_uuid = room_uuid
            row.agora_whiteboard_closed = False
            db.commit()
        participant_role = db.scalar(
            select(Participant.role).where(
                Participant.meeting_id == meeting.id,
                Participant.user_id == user_id,
                Participant.left_at.is_(None),
                Participant.access_revoked.is_(False),
            )
        )
        if participant_role is None:
            raise AgoraIntegrationError("Active meeting membership is required for the whiteboard.", 403)
        room_role = "reader" if participant_role == ParticipantRole.viewer else "writer"
        token_payload = await _json_request(
            client,
            "POST",
            f"https://api.netless.link/v5/tokens/rooms/{row.agora_whiteboard_uuid}",
            service="Whiteboard room token",
            headers={"token": sdk_token, "region": settings.agora_whiteboard_region},
            json_body={"lifespan": 3600000, "role": room_role},
            successful_statuses=(201,),
        )
        room_token = _token_from_response(token_payload, "Whiteboard room token")

    return {
        "app_identifier": app_identifier,
        "region": settings.agora_whiteboard_region,
        "room_uuid": row.agora_whiteboard_uuid,
        "room_token": room_token,
        "uid": str(user_id),
        "role": room_role,
        "can_manage": participant_role in MEETING_CONTROLLER_ROLES,
    }


def _ai_agent_token(meeting: Meeting, agent_uid: str) -> str:
    app_id, app_certificate = _require_core_agora()
    try:
        return build_rtc_token(
            app_id,
            app_certificate,
            f"meetmind_{meeting.id.hex}",
            agent_uid,
            can_publish=True,
        )
    except ValueError as error:
        raise AgoraIntegrationError(f"Conversational AI token configuration is invalid: {error}", 503) from error


def _require_conversational_ai() -> None:
    _require_core_agora()
    if not settings.agora_customer_id or not settings.agora_customer_secret:
        raise AgoraIntegrationError(
            "Agora Conversational AI REST API authentication is not configured. "
            "Set AGORA_CUSTOMER_ID and AGORA_CUSTOMER_SECRET.",
            503,
        )
    if settings.llm_provider.lower() not in {"openai", "openai_compatible"} or not settings.llm_api_key:
        raise AgoraIntegrationError(
            "Conversational AI requires LLM_PROVIDER=openai or openai_compatible and LLM_API_KEY.",
            503,
        )


def _conversational_ai_headers() -> dict[str, str]:
    if not settings.agora_customer_id or not settings.agora_customer_secret:
        raise AgoraIntegrationError(
            "Agora Conversational AI REST API authentication is not configured. "
            "Set AGORA_CUSTOMER_ID and AGORA_CUSTOMER_SECRET.",
            503,
        )
    credential = base64.b64encode(
        f"{settings.agora_customer_id}:{settings.agora_customer_secret}".encode("utf-8")
    ).decode("ascii")
    return {
        "Authorization": f"Basic {credential}",
        "Content-Type": "application/json",
    }


async def start_conversational_ai(meeting: Meeting, host_user_id: UUID, db: Session) -> dict[str, str]:
    _require_conversational_ai()
    row = _meeting_settings(meeting, db)
    if row.agora_ai_agent_id:
        return {"agent_id": row.agora_ai_agent_id, "status": "RUNNING"}

    agent_uid = f"ai_{meeting.id.hex}"
    channel_name = f"meetmind_{meeting.id.hex}"
    token = _ai_agent_token(meeting, agent_uid)
    payload = {
        "name": f"meetmind-ai-{meeting.id.hex}-{uuid4().hex}",
        "properties": {
            "channel": channel_name,
            "token": token,
            "agent_rtc_uid": agent_uid,
            "remote_rtc_uids": [str(host_user_id)],
            "enable_string_uid": True,
            "idle_timeout": 120,
            "asr": {
                "credential_mode": "managed",
                "vendor": "deepgram",
                "language": "en-US",
                "params": {
                    "url": "wss://api.deepgram.com/v1/listen",
                    "model": "nova-3",
                    "language": "en-US",
                },
            },
            "llm": {
                "credential_mode": "byok",
                "vendor": "openai",
                "style": "openai",
                "url": f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                "api_key": settings.llm_api_key,
                "params": {"model": settings.llm_model},
                "system_messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are a concise, helpful AI participant in a live meeting. "
                            "Answer spoken questions clearly and do not claim to be a human."
                        ),
                    }
                ],
                "greeting_message": "Hello, I am the AI meeting assistant. How can I help?",
                "failure_message": "I couldn't process that. Please try again.",
                "max_history": 20,
            },
            "tts": {
                "credential_mode": "managed",
                "vendor": "minimax",
                "params": {
                    "url": "wss://api.minimax.io/ws/v1/t2a_v2",
                    "model": "speech-2.6-turbo",
                    "voice_setting": {"voice_id": "English_captivating_female1"},
                },
            },
        },
    }
    app_id, _ = _require_core_agora()
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.post(
                f"https://api.agora.io/api/conversational-ai-agent/v2/projects/{app_id}/join",
                headers=_conversational_ai_headers(),
                json=payload,
            )
    except httpx.HTTPError as error:
        logger.exception("Agora request failed: service=Conversational AI start")
        raise AgoraIntegrationError("Could not connect to Agora Conversational AI.") from error
    if response.status_code != 200:
        logger.warning("Agora Conversational AI start rejected: status=%s", response.status_code)
        raise AgoraIntegrationError(
            f"Agora Conversational AI rejected the agent session (HTTP {response.status_code})."
        )
    try:
        agent_id = response.json().get("agent_id")
    except (ValueError, AttributeError) as error:
        raise AgoraIntegrationError("Agora Conversational AI returned an invalid response.") from error
    if not isinstance(agent_id, str) or not agent_id:
        raise AgoraIntegrationError("Agora Conversational AI did not return an agent ID.")
    row.agora_ai_agent_id = agent_id
    db.commit()
    return {"agent_id": agent_id, "status": "RUNNING"}


async def _stop_conversational_ai(meeting: Meeting, agent_id: str) -> None:
    app_id, _ = _require_core_agora()
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                f"https://api.agora.io/api/conversational-ai-agent/v2/projects/{app_id}/agents/{agent_id}/leave",
                headers=_conversational_ai_headers(),
            )
    except httpx.HTTPError as error:
        logger.exception("Agora request failed: service=Conversational AI stop")
        raise AgoraIntegrationError("Could not connect to Agora Conversational AI to stop the agent.") from error
    if response.status_code != 200:
        logger.warning("Agora Conversational AI stop rejected: status=%s", response.status_code)
        raise AgoraIntegrationError(
            f"Agora Conversational AI could not stop the agent (HTTP {response.status_code})."
        )


async def stop_conversational_ai(meeting: Meeting, db: Session) -> dict[str, str]:
    row = _meeting_settings(meeting, db)
    if row.agora_ai_agent_id:
        await _stop_conversational_ai(meeting, row.agora_ai_agent_id)
        row.agora_ai_agent_id = None
        db.commit()
    return {"status": "STOPPED"}


async def end_agora_meeting_products(meeting: Meeting, db: Session) -> None:
    row = _meeting_settings(meeting, db)
    if row.agora_ai_agent_id:
        await stop_conversational_ai(meeting, db)

    if row.agora_whiteboard_uuid and not row.agora_whiteboard_closed:
        sdk_token = await _whiteboard_sdk_token()
        async with httpx.AsyncClient(timeout=15) as client:
            await _json_request(
                client,
                "PATCH",
                f"https://api.netless.link/v5/rooms/{row.agora_whiteboard_uuid}",
                service="Whiteboard room close",
                headers={"token": sdk_token, "region": settings.agora_whiteboard_region},
                json_body={"isBan": True},
                successful_statuses=(200, 201),
            )
        row.agora_whiteboard_closed = True
        db.commit()

    if row.agora_chat_room_id:
        _, app_id, app_certificate, base_url = _chat_credentials()
        app_token = _chat_token(app_id, app_certificate, "", app=True)
        async with httpx.AsyncClient(timeout=15) as client:
            await _json_request(
                client,
                "DELETE",
                f"{base_url}/chatrooms/{row.agora_chat_room_id}",
                service="Chat room close",
                headers={"Authorization": f"Bearer {app_token}", "Accept": "application/json"},
                successful_statuses=(200, 204),
            )
        row.agora_chat_room_id = None
        db.commit()

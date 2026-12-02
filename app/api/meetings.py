import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from agora_token_builder import RtcTokenBuilder
from agora_token_builder.RtcTokenBuilder import Role_Publisher, Role_Subscriber
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.database.config import settings
from app.models import (
    ChatBlock,
    ChatConnectionRequest,
    ChatMessage,
    MeetingAccessRequest,
    Meeting,
    MeetingSettings,
    MeetingStatus,
    DirectChatConversation,
    DirectChatParticipant,
    DirectMessage,
    Participant,
    ParticipantRole,
    MEETING_CONTROLLER_ROLES,
    Transcript,
    User,
)
from app.realtime.manager import manager
from app.services.agora_products import (
    AgoraIntegrationError,
    issue_whiteboard_credentials,
    set_whiteboard_permissions,
    set_whiteboard_sharing,
    start_conversational_ai,
    stop_conversational_ai,
)
from app.schemas.chat import (
    ChatConversationResponse,
    ChatParticipantResponse,
    MeetingChatParticipantResponse,
    MeetingPrivateConversationRequest,
)
from app.schemas.meetings import (
    JoinMeetingRequest,
    JoinMeetingResponse,
    MeetingCreateRequest,
    MeetingJoinDecisionRequest,
    MeetingJoinRequestResponse,
    MeetingResponse,
    MeetingUpdateRequest,
    MeetingSettingsResponse,
    MeetingSettingsUpdateRequest,
    WhiteboardPermissionUpdateRequest,
    WhiteboardSharingUpdateRequest,
    ParticipantRoleUpdateRequest,
    ParticipantResponse,
    ChatMessageResponse,
    TranscriptResponse,
)

router = APIRouter(prefix="/api/meetings", tags=["meetings"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def authorized_meeting_query(user_id: UUID):
    participant_access = exists(
        select(Participant.id).where(
            Participant.meeting_id == Meeting.id,
            Participant.user_id == user_id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    return select(Meeting).where(
        or_(Meeting.created_by_id == user_id, participant_access)
    ).options(
        selectinload(Meeting.participants).selectinload(Participant.user),
        selectinload(Meeting.settings),
    )


def get_authorized_meeting(meeting_id: UUID, user: User, db: Session) -> Meeting:
    meeting = db.scalar(authorized_meeting_query(user.id).where(Meeting.id == meeting_id))
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    return meeting


def get_or_create_settings(meeting: Meeting, db: Session) -> MeetingSettings:
    if meeting.settings is None:
        meeting.settings = MeetingSettings()
        db.add(meeting.settings)
        db.flush()
    return meeting.settings


def settings_response(settings: MeetingSettings) -> MeetingSettingsResponse:
    return MeetingSettingsResponse(
        camera_required=bool(settings.camera_required),
        microphone_required=bool(settings.microphone_required),
        allow_camera_toggle=True if settings.allow_camera_toggle is None else settings.allow_camera_toggle,
        allow_microphone_toggle=(
            True if settings.allow_microphone_toggle is None else settings.allow_microphone_toggle
        ),
        auto_task_detection=bool(settings.auto_task_detection),
        speech_source_language=settings.speech_source_language or "en",
        speech_target_language=settings.speech_target_language or "en",
    )


def meeting_chat_conversation_response(
    conversation: DirectChatConversation,
    unread_count: int = 0,
) -> ChatConversationResponse:
    return ChatConversationResponse(
        id=conversation.id,
        kind="direct",
        title=None,
        updated_at=conversation.updated_at,
        participants=[
            ChatParticipantResponse(
                user_id=participant.user_id,
                name=participant.user.name,
                display_name=participant.user.display_name,
                last_read_at=participant.last_read_at,
                username=participant.user.username,
                profile_picture_url=participant.user.profile_picture_url,
            )
            for participant in conversation.participants
        ],
        unread_count=unread_count,
    )


def serialize_meeting(meeting: Meeting) -> MeetingResponse:
    settings = meeting.settings or MeetingSettings(
        camera_required=False,
        microphone_required=False,
        allow_camera_toggle=True,
        allow_microphone_toggle=True,
    )
    participants = [
        ParticipantResponse(
            user_id=participant.user_id,
            role=participant.role,
            joined_at=participant.joined_at,
            left_at=participant.left_at,
            name=participant.user.name if participant.user else None,
        )
        for participant in meeting.participants
    ]
    host = next(
        (
            participant
            for participant in meeting.participants
            if participant.role == ParticipantRole.host
        ),
        None,
    )
    # Older meetings can have a participant row with a stale non-host role.
    # The creator remains the effective host when no host role is assigned.
    effective_host_id = host.user_id if host else meeting.created_by_id
    return MeetingResponse(
        id=meeting.id,
        created_by_id=meeting.created_by_id,
        host_user_id=effective_host_id,
        title=meeting.title,
        description=meeting.description,
        start_time=meeting.start_time,
        end_time=meeting.end_time,
        language=meeting.language,
        meeting_type=meeting.meeting_type,
        privacy_mode=meeting.privacy_mode,
        status=meeting.status,
        created_at=meeting.created_at,
        participants=participants,
        settings=settings_response(settings),
    )


@router.post("", response_model=MeetingResponse, status_code=status.HTTP_201_CREATED)
def create_meeting(payload: MeetingCreateRequest, current_user: CurrentUser, db: DbSession) -> MeetingResponse:
    if payload.start_time and payload.end_time and payload.end_time <= payload.start_time:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="End time must be after start time")
    invitee_ids = list(dict.fromkeys(user_id for user_id in payload.invitee_ids if user_id != current_user.id))
    invitees = db.scalars(select(User).where(User.id.in_(invitee_ids), User.is_active.is_(True))).all() if invitee_ids else []
    if len(invitees) != len(invitee_ids):
        raise HTTPException(status_code=422, detail="One or more meeting invitees are unavailable")
    for invitee_id in invitee_ids:
        accepted = db.scalar(select(ChatConnectionRequest.id).where(
            ChatConnectionRequest.status == "accepted",
            or_(
                (ChatConnectionRequest.sender_id == current_user.id) & (ChatConnectionRequest.recipient_id == invitee_id),
                (ChatConnectionRequest.sender_id == invitee_id) & (ChatConnectionRequest.recipient_id == current_user.id),
            ),
        ))
        blocked = db.scalar(select(ChatBlock.id).where(or_(
            (ChatBlock.blocker_id == current_user.id) & (ChatBlock.blocked_id == invitee_id),
            (ChatBlock.blocker_id == invitee_id) & (ChatBlock.blocked_id == current_user.id),
        )))
        if not accepted or blocked:
            raise HTTPException(status_code=403, detail="Meetings can only be started with accepted connections")
    meeting = Meeting(
        created_by_id=current_user.id,
        title=payload.title.strip(),
        description=payload.description,
        start_time=payload.start_time,
        end_time=payload.end_time,
        scheduled_at=payload.start_time,
        language=payload.language.lower(),
        meeting_type=payload.meeting_type.lower(),
        privacy_mode=payload.privacy_mode.lower(),
    )
    meeting.participants.append(
        Participant(user_id=current_user.id, role=ParticipantRole.host, joined_at=datetime.now(timezone.utc))
    )
    meeting.participants.extend(
        Participant(user_id=user_id, role=ParticipantRole.viewer if payload.meeting_type.lower() == "broadcast" else ParticipantRole.participant)
        for user_id in invitee_ids
    )
    meeting.settings = MeetingSettings()
    db.add(meeting)
    db.commit()
    db.refresh(meeting)
    meeting = db.scalar(authorized_meeting_query(current_user.id).where(Meeting.id == meeting.id))
    return serialize_meeting(meeting)


@router.get("", response_model=list[MeetingResponse])
def list_meetings(current_user: CurrentUser, db: DbSession) -> list[MeetingResponse]:
    meetings = db.scalars(authorized_meeting_query(current_user.id).order_by(Meeting.created_at.desc())).unique().all()
    return [serialize_meeting(meeting) for meeting in meetings]


@router.get("/{meeting_id}/settings", response_model=MeetingSettingsResponse)
def get_meeting_settings(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> MeetingSettingsResponse:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    settings = get_or_create_settings(meeting, db)
    db.commit()
    return settings_response(settings)


@router.get("/{meeting_id}/chat", response_model=list[ChatMessageResponse])
def get_chat_messages(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> list[ChatMessageResponse]:
    get_authorized_meeting(meeting_id, current_user, db)
    messages = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.meeting_id == meeting_id)
        .options(selectinload(ChatMessage.sender))
        .order_by(ChatMessage.created_at.desc())
        .limit(100)
    ).all()
    return [
        ChatMessageResponse(
            id=message.id,
            meeting_id=message.meeting_id,
            sender_id=message.sender_id,
            sender_name=message.sender.name,
            sender_profile_picture_url=message.sender.profile_picture_url,
            content=message.content,
            created_at=message.created_at,
        )
        for message in reversed(messages)
    ]


@router.get("/{meeting_id}/chat/participants", response_model=list[MeetingChatParticipantResponse])
def get_meeting_chat_participants(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[MeetingChatParticipantResponse]:
    get_authorized_meeting(meeting_id, current_user, db)
    rows = db.execute(
        select(Participant.user_id, User.name, User.display_name, User.profile_picture_url)
        .join(User, User.id == Participant.user_id)
        .where(
            Participant.meeting_id == meeting_id,
            Participant.user_id != current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
            User.is_active.is_(True),
        )
        .order_by(User.display_name, User.name)
    ).all()
    return [
        MeetingChatParticipantResponse(
            id=user_id,
            name=name,
            display_name=display_name,
            profile_picture_url=profile_picture_url,
        )
        for user_id, name, display_name, profile_picture_url in rows
    ]


@router.get(
    "/{meeting_id}/chat/private-conversations",
    response_model=list[ChatConversationResponse],
)
def get_meeting_private_conversations(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[ChatConversationResponse]:
    get_authorized_meeting(meeting_id, current_user, db)
    conversations = db.scalars(
        select(DirectChatConversation)
        .join(DirectChatParticipant)
        .where(
            DirectChatConversation.meeting_id == meeting_id,
            DirectChatParticipant.user_id == current_user.id,
        )
        .options(selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user))
        .order_by(DirectChatConversation.updated_at.desc())
        .limit(100)
    ).unique().all()
    if not conversations:
        return []

    unread_rows = db.execute(
        select(DirectChatParticipant.conversation_id, func.count(DirectMessage.id))
        .outerjoin(
            DirectMessage,
            and_(
                DirectMessage.conversation_id == DirectChatParticipant.conversation_id,
                DirectMessage.sender_id != current_user.id,
                DirectMessage.is_deleted.is_(False),
                or_(
                    DirectChatParticipant.last_read_at.is_(None),
                    DirectMessage.created_at > DirectChatParticipant.last_read_at,
                ),
            ),
        )
        .where(
            DirectChatParticipant.user_id == current_user.id,
            DirectChatParticipant.conversation_id.in_([conversation.id for conversation in conversations]),
        )
        .group_by(DirectChatParticipant.conversation_id)
    ).all()
    unread_by_conversation = dict(unread_rows)
    return [
        meeting_chat_conversation_response(conversation, unread_by_conversation.get(conversation.id, 0))
        for conversation in conversations
    ]


@router.post(
    "/{meeting_id}/chat/private-conversations",
    response_model=ChatConversationResponse,
)
def get_or_create_meeting_private_conversation(
    meeting_id: UUID,
    payload: MeetingPrivateConversationRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    get_authorized_meeting(meeting_id, current_user, db)
    if payload.recipient_id == current_user.id:
        raise HTTPException(status_code=422, detail="Choose another meeting participant.")
    db.scalar(select(Meeting.id).where(Meeting.id == meeting_id).with_for_update())
    recipient = db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == payload.recipient_id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if recipient is None:
        raise HTTPException(status_code=404, detail="Meeting participant not found.")

    conversation_query = (
        select(DirectChatConversation)
        .where(
            DirectChatConversation.meeting_id == meeting_id,
            DirectChatConversation.kind == "direct",
            exists(
                select(DirectChatParticipant.id).where(
                    DirectChatParticipant.conversation_id == DirectChatConversation.id,
                    DirectChatParticipant.user_id == current_user.id,
                )
            ),
            exists(
                select(DirectChatParticipant.id).where(
                    DirectChatParticipant.conversation_id == DirectChatConversation.id,
                    DirectChatParticipant.user_id == payload.recipient_id,
                )
            ),
        )
        .options(selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user))
    )
    conversation = db.scalar(conversation_query)
    if conversation is None:
        direct_user_low_id, direct_user_high_id = sorted((current_user.id, payload.recipient_id))
        conversation = DirectChatConversation(
            created_by_id=current_user.id,
            meeting_id=meeting_id,
            kind="direct",
            direct_user_low_id=direct_user_low_id,
            direct_user_high_id=direct_user_high_id,
        )
        conversation.participants = [
            DirectChatParticipant(user_id=current_user.id),
            DirectChatParticipant(user_id=payload.recipient_id),
        ]
        db.add(conversation)
        db.commit()
        conversation = db.scalar(conversation_query)
    return meeting_chat_conversation_response(conversation)


@router.get("/{meeting_id}/transcripts", response_model=list[TranscriptResponse])
def get_meeting_transcripts(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[TranscriptResponse]:
    role = db.scalar(
        select(Participant.role).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
        )
    )
    if role is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Transcript access is for meeting participants only")

    rows = db.execute(
        select(Transcript, User.name)
        .outerjoin(User, Transcript.speaker_id == User.id)
        .where(Transcript.meeting_id == meeting_id)
        .order_by(Transcript.sequence_number, Transcript.created_at, Transcript.id)
    ).all()
    return [
        TranscriptResponse(
            id=transcript.id,
            sequence_number=transcript.sequence_number,
            speaker_id=transcript.speaker_id,
            speaker_name=speaker_name,
            text=transcript.content,
            original_text=transcript.original_content,
            language=transcript.language,
            target_language=transcript.target_language,
            started_at=transcript.started_at,
            ended_at=transcript.ended_at,
            timestamp=transcript.ended_at or transcript.created_at,
            confidence=transcript.confidence,
        )
        for transcript, speaker_name in rows
    ]


@router.get("/{meeting_id}/ice-servers")
def get_ice_servers(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> dict:
    get_authorized_meeting(meeting_id, current_user, db)
    servers: list[dict] = []
    if settings.stun_urls:
        servers.append({"urls": settings.stun_urls})
    turn_configured = bool(
        settings.turn_urls
        and (
            settings.turn_shared_secret
            or (settings.turn_username and settings.turn_credential)
        )
    )
    if turn_configured:
        turn_server: dict[str, object] = {"urls": settings.turn_urls}
        if settings.turn_shared_secret:
            expiry = int(time.time()) + 3600
            username = f"{expiry}:{current_user.id}"
            digest = hmac.new(
                settings.turn_shared_secret.encode("utf-8"),
                username.encode("utf-8"),
                hashlib.sha1,
            ).digest()
            turn_server.update(
                {
                    "username": username,
                    "credential": base64.b64encode(digest).decode("ascii"),
                    "credentialType": "password",
                }
            )
        elif settings.turn_username and settings.turn_credential:
            turn_server.update(
                {
                    "username": settings.turn_username,
                    "credential": settings.turn_credential,
                    "credentialType": "password",
                }
            )
        servers.append(turn_server)
    return {"ice_servers": servers, "turn_configured": turn_configured, "ttl": 3600}


@router.get("/{meeting_id}/agora-token")
def get_agora_token(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> dict[str, str | int]:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    participant_role = db.scalar(
        select(Participant.role).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if participant_role is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active meeting membership required.")
    if not settings.agora_app_id or not settings.agora_app_certificate:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agora is not configured. Set AGORA_APP_ID and AGORA_APP_CERTIFICATE on the API server.",
        )

    channel_name = f"meetmind_{meeting_id.hex}"
    user_account = str(current_user.id)
    privilege_expired_at = int(time.time()) + 3600
    is_audience = participant_role == ParticipantRole.viewer
    rtc_token = RtcTokenBuilder.buildTokenWithAccount(
        settings.agora_app_id,
        settings.agora_app_certificate,
        channel_name,
        user_account,
        Role_Subscriber if is_audience else Role_Publisher,
        privilege_expired_at,
    )
    return {
        "app_id": settings.agora_app_id,
        "channel": channel_name,
        "token": rtc_token,
        "uid": user_account,
        "expires_at": privilege_expired_at,
        "mode": "live" if meeting.meeting_type == "broadcast" else "rtc",
        "client_role": "audience" if is_audience else "host",
    }


@router.get("/{meeting_id}/agora/ai-agent")
def get_ai_agent_status(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, bool]:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    participant = db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active meeting membership required.")
    settings_row = get_or_create_settings(meeting, db)
    db.commit()
    return {"running": bool(settings_row.agora_ai_agent_id)}


@router.post("/{meeting_id}/agora/ai-agent")
async def start_ai_agent(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, str]:
    meeting = get_host_meeting(meeting_id, current_user, db)
    if meeting.status != MeetingStatus.live:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Start the meeting before starting its AI assistant.",
        )
    try:
        result = await start_conversational_ai(meeting, current_user.id, db)
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    await manager.broadcast(
        meeting_id,
        {"type": "AI_AGENT_STATE", "payload": {"running": True}},
    )
    return {"status": result["status"]}


@router.delete("/{meeting_id}/agora/ai-agent")
async def stop_ai_agent(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, str]:
    meeting = get_host_meeting(meeting_id, current_user, db)
    try:
        result = await stop_conversational_ai(meeting, db)
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    await manager.broadcast(
        meeting_id,
        {"type": "AI_AGENT_STATE", "payload": {"running": False}},
    )
    return result


@router.get("/{meeting_id}/whiteboard/token")
async def get_whiteboard_token(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, str | bool]:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    participant = db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active meeting membership required.")
    if meeting.status in {MeetingStatus.completed, MeetingStatus.cancelled}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The whiteboard is no longer available.")
    try:
        return await issue_whiteboard_credentials(meeting, current_user.id, db)
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error


@router.get("/{meeting_id}/whiteboard/access")
def get_whiteboard_access(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, bool | int]:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    role = db.scalar(
        select(Participant.role).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if role is None:
        raise HTTPException(status_code=403, detail="Active meeting membership is required.")
    settings_row = get_or_create_settings(meeting, db)
    db.commit()
    return {
        "shared": settings_row.agora_whiteboard_shared,
        "allow_participant_editing": settings_row.agora_whiteboard_allow_participant_editing,
        "allow_participant_export": settings_row.agora_whiteboard_allow_participant_export,
        "can_manage": role in MEETING_CONTROLLER_ROLES,
        "is_host": role == ParticipantRole.host,
        "connected_count": manager.whiteboard_participant_count(meeting_id),
    }


@router.get("/{meeting_id}/whiteboard/export-access")
def get_whiteboard_export_access(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, bool]:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    role = db.scalar(
        select(Participant.role).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    if role is None:
        raise HTTPException(status_code=403, detail="Active meeting membership is required.")
    if meeting.status in {MeetingStatus.completed, MeetingStatus.cancelled}:
        raise HTTPException(status_code=409, detail="The whiteboard is no longer available.")
    settings_row = get_or_create_settings(meeting, db)
    db.commit()
    if settings_row.agora_whiteboard_closed or not settings_row.agora_whiteboard_uuid:
        raise HTTPException(status_code=409, detail="The whiteboard is unavailable.")
    can_export = (
        role == ParticipantRole.host
        or settings_row.agora_whiteboard_allow_participant_export
    )
    if not settings_row.agora_whiteboard_shared or not can_export:
        raise HTTPException(status_code=403, detail="Whiteboard export is not allowed.")
    return {"allowed": True}


@router.patch("/{meeting_id}/whiteboard/sharing")
async def update_whiteboard_sharing(
    meeting_id: UUID,
    payload: WhiteboardSharingUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, bool | int]:
    meeting = get_host_meeting(meeting_id, current_user, db)
    try:
        result = await set_whiteboard_sharing(meeting, payload.shared, db)
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    if not result["shared"]:
        manager.clear_whiteboard_presence(meeting_id)
    result["connected_count"] = manager.whiteboard_participant_count(meeting_id)
    await manager.broadcast(
        meeting_id,
        {"type": "WHITEBOARD_ACCESS_UPDATED", "payload": result},
    )
    return result


@router.patch("/{meeting_id}/whiteboard/permissions")
async def update_whiteboard_permissions(
    meeting_id: UUID,
    payload: WhiteboardPermissionUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> dict[str, bool | int]:
    meeting = get_host_meeting(meeting_id, current_user, db)
    if (
        payload.allow_participant_editing is None
        and payload.allow_participant_export is None
    ):
        raise HTTPException(status_code=422, detail="Choose a whiteboard permission to update.")
    try:
        result = await set_whiteboard_permissions(
            meeting,
            db,
            allow_editing=payload.allow_participant_editing,
            allow_export=payload.allow_participant_export,
        )
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    if payload.allow_participant_editing is not None and result["shared"]:
        manager.clear_whiteboard_presence(meeting_id)
    result["connected_count"] = manager.whiteboard_participant_count(meeting_id)
    await manager.broadcast(
        meeting_id,
        {"type": "WHITEBOARD_ACCESS_UPDATED", "payload": result},
    )
    return result


@router.patch("/{meeting_id}/settings", response_model=MeetingSettingsResponse)
async def update_meeting_settings(
    meeting_id: UUID,
    payload: MeetingSettingsUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingSettingsResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    settings = get_or_create_settings(meeting, db)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(settings, field, value)
    db.commit()
    settings = get_or_create_settings(meeting, db)
    response = settings_response(settings)
    await manager.broadcast(
        meeting_id,
        {"type": "MEETING_SETTINGS_UPDATED", "payload": response.model_dump()},
    )
    for user_id in manager.connected_users(meeting_id):
        if db.scalar(
            select(Participant.id).where(
                Participant.meeting_id == meeting_id,
                Participant.user_id == user_id,
                Participant.role.in_(MEETING_CONTROLLER_ROLES),
                Participant.left_at.is_(None),
            )
        ):
            continue
        state = manager.get_user_media_state(meeting_id, user_id)
        if state and (
            (settings.camera_required and not state.video_enabled)
            or (settings.microphone_required and not state.audio_enabled)
        ):
            await manager.send_to_user(
                meeting_id,
                user_id,
                {"type": "MEDIA_REQUIREMENT_CHANGED", "payload": response.model_dump()},
            )
    return response


@router.get("/{meeting_id}", response_model=MeetingResponse)
def get_meeting(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> MeetingResponse:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    get_or_create_settings(meeting, db)
    db.commit()
    return serialize_meeting(meeting)


def get_host_meeting(meeting_id: UUID, user: User, db: Session) -> Meeting:
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id))
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    participant = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    )
    active_controller_exists = db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == meeting_id,
            Participant.role.in_(MEETING_CONTROLLER_ROLES),
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    ) is not None
    creator_fallback = user.id == meeting.created_by_id and not active_controller_exists
    if not creator_fallback and (participant is None or participant.role not in MEETING_CONTROLLER_ROLES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the meeting host can perform this action")
    return meeting


@router.patch("/{meeting_id}", response_model=MeetingResponse)
def update_meeting(
    meeting_id: UUID,
    payload: MeetingUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    changes = payload.model_dump(exclude_unset=True)
    if "title" in changes:
        meeting.title = changes["title"].strip()
    if "description" in changes:
        meeting.description = changes["description"]
    if "privacy_mode" in changes:
        meeting.privacy_mode = changes["privacy_mode"].lower()
    if payload.start_time is not None and payload.end_time is not None and payload.end_time <= payload.start_time:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="End time must be after start time")
    if "start_time" in changes:
        meeting.start_time = changes["start_time"]
        meeting.scheduled_at = changes["start_time"]
    if "end_time" in changes:
        meeting.end_time = changes["end_time"]
    db.commit()
    return serialize_meeting(get_authorized_meeting(meeting_id, current_user, db))


@router.post("/{meeting_id}/start", response_model=MeetingResponse)
async def start_meeting(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> MeetingResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    now = datetime.now(timezone.utc)
    meeting.status = MeetingStatus.live
    meeting.started_at = meeting.started_at or now
    db.commit()
    await manager.broadcast(
        meeting_id,
        {"type": "MEETING_STARTED", "payload": {"started_at": meeting.started_at.isoformat()}},
    )
    return serialize_meeting(get_authorized_meeting(meeting_id, current_user, db))


@router.post("/{meeting_id}/end", response_model=MeetingResponse)
async def end_meeting(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> MeetingResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    try:
        await stop_conversational_ai(meeting, db)
    except AgoraIntegrationError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    now = datetime.now(timezone.utc)
    meeting.status = MeetingStatus.completed
    meeting.ended_at = now
    db.commit()
    await manager.broadcast(
        meeting_id,
        {"type": "AI_AGENT_STATE", "payload": {"running": False}},
    )
    await manager.broadcast(meeting_id, {"type": "MEETING_ENDED", "payload": {"reason": "The meeting has ended."}})
    await manager.close_meeting(meeting_id, 4000, "Meeting ended")
    return serialize_meeting(get_authorized_meeting(meeting_id, current_user, db))


@router.post("/{meeting_id}/join", response_model=JoinMeetingResponse)
async def join_meeting(
    meeting_id: UUID,
    payload: JoinMeetingRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> JoinMeetingResponse:
    meeting = db.scalar(
        select(Meeting)
        .where(Meeting.id == meeting_id)
        .options(selectinload(Meeting.participants))
        .with_for_update()
    )
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    if meeting.status in {MeetingStatus.completed, MeetingStatus.cancelled}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This meeting is no longer accepting participants")

    participant = db.scalar(
        select(Participant).where(Participant.meeting_id == meeting_id, Participant.user_id == current_user.id)
    )
    now = datetime.now(timezone.utc)
    if participant is not None and not participant.access_revoked:
        participant.joined_at = participant.joined_at or now
        participant.left_at = None
        db.commit()
        return JoinMeetingResponse(meeting_id=meeting_id, status="admitted")

    is_public = (meeting.privacy_mode or "private").lower() == "public"
    if is_public:
        if participant is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Meeting access was revoked by the host.",
            )
        db.add(
            Participant(
                meeting_id=meeting_id,
                user_id=current_user.id,
                role=(
                    ParticipantRole.viewer
                    if meeting.meeting_type == "broadcast"
                    else ParticipantRole.participant
                ),
                joined_at=now,
            )
        )
        db.commit()
        return JoinMeetingResponse(meeting_id=meeting_id, status="admitted")

    access_request = db.scalar(
        select(MeetingAccessRequest)
        .where(
            MeetingAccessRequest.meeting_id == meeting_id,
            MeetingAccessRequest.requester_id == current_user.id,
        )
        .with_for_update()
    )
    if access_request is None:
        access_request = MeetingAccessRequest(
            meeting_id=meeting_id,
            requester_id=current_user.id,
            status="pending",
        )
        db.add(access_request)
    else:
        access_request.status = "pending"
        access_request.decided_by_id = None
        access_request.decided_at = None
        access_request.created_at = now
    db.flush()
    host_ids = db.scalars(
        select(Participant.user_id).where(
            Participant.meeting_id == meeting_id,
            Participant.role.in_(MEETING_CONTROLLER_ROLES),
            Participant.left_at.is_(None),
        )
    ).all() or [meeting.created_by_id]
    request_payload = {
        "request_id": str(access_request.id),
        "user_id": str(current_user.id),
        "user_name": current_user.name,
        "created_at": access_request.created_at.isoformat(),
    }
    db.commit()
    for host_id in host_ids:
        await manager.send_to_user(meeting_id, host_id, {"type": "JOIN_REQUESTED", "payload": request_payload})
    return JoinMeetingResponse(meeting_id=meeting_id, status="pending")


@router.get("/{meeting_id}/join-request", response_model=JoinMeetingResponse)
def get_join_request_status(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> JoinMeetingResponse:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    if meeting.status in {MeetingStatus.completed, MeetingStatus.cancelled}:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This meeting is no longer available")
    participant = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
        )
    )
    if participant is not None and not participant.access_revoked and participant.left_at is None:
        return JoinMeetingResponse(meeting_id=meeting_id, status="admitted")
    access_request = db.scalar(
        select(MeetingAccessRequest).where(
            MeetingAccessRequest.meeting_id == meeting_id,
            MeetingAccessRequest.requester_id == current_user.id,
        )
    )
    if access_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No access request was found")
    if access_request.status not in {"pending", "rejected"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Meeting access state is inconsistent")
    return JoinMeetingResponse(meeting_id=meeting_id, status=access_request.status)


@router.get("/{meeting_id}/join-requests", response_model=list[MeetingJoinRequestResponse])
def list_meeting_join_requests(
    meeting_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[MeetingJoinRequestResponse]:
    meeting = get_host_meeting(meeting_id, current_user, db)
    requests = db.scalars(
        select(MeetingAccessRequest)
        .where(
            MeetingAccessRequest.meeting_id == meeting.id,
            MeetingAccessRequest.status == "pending",
        )
        .options(selectinload(MeetingAccessRequest.requester))
        .order_by(MeetingAccessRequest.created_at)
    ).all()
    return [
        MeetingJoinRequestResponse(
            id=request.id,
            user_id=request.requester_id,
            user_name=request.requester.name,
            created_at=request.created_at,
        )
        for request in requests
    ]


@router.patch(
    "/{meeting_id}/join-requests/{request_id}",
    response_model=MeetingJoinRequestResponse,
)
def decide_meeting_join_request(
    meeting_id: UUID,
    request_id: UUID,
    payload: MeetingJoinDecisionRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingJoinRequestResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    if meeting.status in {MeetingStatus.completed, MeetingStatus.cancelled}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This meeting is no longer accepting participants")
    access_request = db.scalar(
        select(MeetingAccessRequest)
        .where(
            MeetingAccessRequest.id == request_id,
            MeetingAccessRequest.meeting_id == meeting.id,
        )
        .options(selectinload(MeetingAccessRequest.requester))
        .with_for_update()
    )
    if access_request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Join request not found")
    if access_request.status != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This join request has already been decided")

    now = datetime.now(timezone.utc)
    access_request.status = "approved" if payload.decision == "approve" else "rejected"
    access_request.decided_by_id = current_user.id
    access_request.decided_at = now
    if payload.decision == "approve":
        participant = db.scalar(
            select(Participant).where(
                Participant.meeting_id == meeting.id,
                Participant.user_id == access_request.requester_id,
            )
        )
        if participant is None:
            participant = Participant(
                meeting_id=meeting.id,
                user_id=access_request.requester_id,
                role=(
                    ParticipantRole.viewer
                    if meeting.meeting_type == "broadcast"
                    else ParticipantRole.participant
                ),
                joined_at=now,
            )
            db.add(participant)
        else:
            participant.access_revoked = False
            participant.left_at = None
            participant.joined_at = participant.joined_at or now

    db.commit()
    return MeetingJoinRequestResponse(
        id=access_request.id,
        user_id=access_request.requester_id,
        user_name=access_request.requester.name,
        created_at=access_request.created_at,
    )


@router.patch("/{meeting_id}/participants/{user_id}", response_model=MeetingResponse)
async def update_participant_role(
    meeting_id: UUID,
    user_id: UUID,
    payload: ParticipantRoleUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    if user_id == current_user.id or payload.role == ParticipantRole.host:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The host role cannot be reassigned")
    participant = db.scalar(
        select(Participant).where(Participant.meeting_id == meeting.id, Participant.user_id == user_id)
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participant not found")
    participant.role = payload.role
    participant.left_at = None
    participant.access_revoked = False
    db.commit()
    response = serialize_meeting(get_authorized_meeting(meeting_id, current_user, db))
    await manager.broadcast(
        meeting_id,
        {
            "type": "PARTICIPANT_ROLE_UPDATED",
            "payload": {"user_id": str(user_id), "role": participant.role.value},
        },
    )
    return response


@router.post("/{meeting_id}/participants/{user_id}/host", response_model=MeetingResponse)
async def transfer_host(
    meeting_id: UUID,
    user_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingResponse:
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id).with_for_update())
    if meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")

    current_host = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
        )
    )
    if current_host is None or current_host.role not in MEETING_CONTROLLER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the current host can transfer host access")
    if user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="You are already the meeting host")

    new_host = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == user_id,
            Participant.left_at.is_(None),
        )
    )
    if new_host is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active participant not found")

    previous_host_id = current_host.user_id
    current_host.role = ParticipantRole.participant
    new_host.role = ParticipantRole.host
    db.commit()

    updated_meeting = db.scalar(
        authorized_meeting_query(current_user.id).where(Meeting.id == meeting_id)
    )
    if updated_meeting is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    response = serialize_meeting(updated_meeting)
    await manager.broadcast(
        meeting_id,
        {
            "type": "HOST_TRANSFERRED",
            "payload": {
                "previous_host_user_id": str(previous_host_id),
                "host_user_id": str(new_host.user_id),
                "host_name": new_host.user.name if new_host.user else None,
            },
        },
    )
    return response


@router.delete("/{meeting_id}/participants/{user_id}", response_model=MeetingResponse)
async def remove_participant(
    meeting_id: UUID,
    user_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> MeetingResponse:
    meeting = get_host_meeting(meeting_id, current_user, db)
    if user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The host cannot remove themselves")
    participant = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting.id,
            Participant.user_id == user_id,
            Participant.left_at.is_(None),
        )
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active participant not found")
    participant.left_at = datetime.now(timezone.utc)
    participant.access_revoked = True
    db.commit()
    removed_user = db.get(User, user_id)
    if removed_user:
        await manager.broadcast(
            meeting_id,
            {"type": "PARTICIPANT_LEFT", "payload": {**{"user_id": str(user_id), "name": removed_user.name}}},
        )
    await manager.close_user(meeting_id, user_id, 4403, "Meeting access revoked")
    return serialize_meeting(get_authorized_meeting(meeting_id, current_user, db))


@router.post("/{meeting_id}/leave", response_model=MeetingResponse)
async def leave_meeting(meeting_id: UUID, current_user: CurrentUser, db: DbSession) -> MeetingResponse:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    participant = db.scalar(
        select(Participant).where(
            Participant.meeting_id == meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
        )
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not a participant in this meeting")
    participant.left_at = datetime.now(timezone.utc)
    db.commit()
    await manager.broadcast(
        meeting_id,
        {
            "type": "PARTICIPANT_LEFT",
            "payload": {"user_id": str(current_user.id), "name": current_user.name},
        },
    )
    await manager.close_user(meeting_id, current_user.id, 4403, "Participant left the meeting")
    return serialize_meeting(meeting)

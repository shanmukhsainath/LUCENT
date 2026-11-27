import json
import logging
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_current_user
from app.core.security import decode_access_token
from app.database.session import SessionLocal, get_db
from app.models import DirectChatConversation, DirectChatParticipant, DirectMessage, User
from app.realtime.direct_chat_manager import direct_chat_manager
from app.schemas.chat import (
    ChatConversationCreateRequest,
    ChatConversationResponse,
    ChatParticipantResponse,
    ChatUserResponse,
    DirectMessageCreateRequest,
    DirectMessageResponse,
)


router = APIRouter(prefix="/api/chat", tags=["private and group chat"])
websocket_router = APIRouter(tags=["private and group chat"])
logger = logging.getLogger(__name__)
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def _conversation_query(conversation_id: UUID):
    return (
        select(DirectChatConversation)
        .where(DirectChatConversation.id == conversation_id)
        .options(
            selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user)
        )
    )


def _authorized_conversation(
    conversation_id: UUID,
    current_user: User,
    db: Session,
) -> DirectChatConversation:
    conversation = db.scalar(
        _conversation_query(conversation_id).where(
            exists(
                select(DirectChatParticipant.id).where(
                    DirectChatParticipant.conversation_id == DirectChatConversation.id,
                    DirectChatParticipant.user_id == current_user.id,
                )
            )
        )
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


def _conversation_response(conversation: DirectChatConversation) -> ChatConversationResponse:
    return ChatConversationResponse(
        id=conversation.id,
        kind=conversation.kind,
        title=conversation.title,
        updated_at=conversation.updated_at,
        participants=[
            ChatParticipantResponse(
                user_id=participant.user_id,
                name=participant.user.name,
                display_name=participant.user.display_name,
                last_read_at=participant.last_read_at,
            )
            for participant in conversation.participants
        ],
    )


def _message_response(message: DirectMessage) -> DirectMessageResponse:
    return DirectMessageResponse(
        id=message.id,
        conversation_id=message.conversation_id,
        sender_id=message.sender_id,
        sender_name=message.sender.name,
        content=message.content,
        created_at=message.created_at,
    )


@router.get("/users", response_model=list[ChatUserResponse])
def search_chat_users(
    current_user: CurrentUser,
    db: DbSession,
    query: str = Query(default="", max_length=120),
) -> list[ChatUserResponse]:
    term = query.strip()
    if len(term) < 2:
        return []
    users = db.scalars(
        select(User)
        .where(
            User.is_active.is_(True),
            User.id != current_user.id,
            or_(User.name.ilike(f"%{term}%"), User.email.ilike(f"%{term}%")),
        )
        .order_by(User.name)
        .limit(30)
    ).all()
    return [
        ChatUserResponse(id=user.id, name=user.name, display_name=user.display_name)
        for user in users
    ]


@router.get("/conversations", response_model=list[ChatConversationResponse])
def list_chat_conversations(
    current_user: CurrentUser,
    db: DbSession,
) -> list[ChatConversationResponse]:
    conversations = db.scalars(
        select(DirectChatConversation)
        .join(DirectChatParticipant)
        .where(DirectChatParticipant.user_id == current_user.id)
        .options(
            selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user)
        )
        .order_by(DirectChatConversation.updated_at.desc())
        .limit(100)
    ).unique().all()
    return [_conversation_response(conversation) for conversation in conversations]


@router.post(
    "/conversations",
    response_model=ChatConversationResponse,
)
def create_chat_conversation(
    payload: ChatConversationCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    participant_ids = list(dict.fromkeys(
        participant_id for participant_id in payload.participant_ids
        if participant_id != current_user.id
    ))
    if not participant_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Select at least one other active user.",
        )
    users = db.scalars(
        select(User).where(User.id.in_(participant_ids), User.is_active.is_(True))
    ).all()
    if len(users) != len(participant_ids):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="One or more selected users are unavailable.")

    kind = "direct" if len(participant_ids) == 1 else "group"
    if kind == "direct":
        other_user_id = participant_ids[0]
        existing = db.scalar(
            select(DirectChatConversation).options(
                selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user)
            ).where(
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
                        DirectChatParticipant.user_id == other_user_id,
                    )
                ),
            )
        )
        if existing:
            return _conversation_response(existing)

    title = payload.title.strip() if payload.title else None
    if kind == "group" and not title:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Group conversations need a name.",
        )
    conversation = DirectChatConversation(
        created_by_id=current_user.id,
        kind=kind,
        title=title,
    )
    conversation.participants = [
        DirectChatParticipant(user_id=user_id)
        for user_id in [current_user.id, *participant_ids]
    ]
    db.add(conversation)
    db.commit()
    saved = db.scalar(_conversation_query(conversation.id))
    return _conversation_response(saved)


@router.get("/conversations/{conversation_id}/messages", response_model=list[DirectMessageResponse])
def list_chat_messages(
    conversation_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    before: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[DirectMessageResponse]:
    _authorized_conversation(conversation_id, current_user, db)
    query = select(DirectMessage).where(DirectMessage.conversation_id == conversation_id)
    if before is not None:
        query = query.where(DirectMessage.created_at < before)
    messages = db.scalars(
        query.options(selectinload(DirectMessage.sender))
        .order_by(DirectMessage.created_at.desc())
        .limit(limit)
    ).all()
    return [_message_response(message) for message in reversed(messages)]


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=DirectMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_chat_message(
    conversation_id: UUID,
    payload: DirectMessageCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> DirectMessageResponse:
    conversation = _authorized_conversation(conversation_id, current_user, db)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Message cannot be empty.")
    message = DirectMessage(
        conversation_id=conversation_id,
        sender_id=current_user.id,
        content=content,
    )
    conversation.updated_at = datetime.now(timezone.utc)
    db.add(message)
    db.commit()
    db.refresh(message)
    db.refresh(message, attribute_names=["sender"])
    response = _message_response(message)
    await direct_chat_manager.broadcast(
        conversation_id,
        {"type": "MESSAGE_CREATED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.post("/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_chat_read(
    conversation_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    _authorized_conversation(conversation_id, current_user, db)
    membership = db.scalar(
        select(DirectChatParticipant).where(
            DirectChatParticipant.conversation_id == conversation_id,
            DirectChatParticipant.user_id == current_user.id,
        )
    )
    membership.last_read_at = datetime.now(timezone.utc)
    db.commit()


def _websocket_user(token: str, db: Session) -> User | None:
    try:
        user_id = decode_access_token(token)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
    user = db.get(User, user_id)
    return user if user and user.is_active else None


@websocket_router.websocket("/ws/chat/{conversation_id}")
async def direct_chat_websocket(websocket: WebSocket, conversation_id: UUID) -> None:
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401, reason="Authentication required")
        return
    with SessionLocal() as db:
        user = _websocket_user(token, db)
        membership = db.scalar(
            select(DirectChatParticipant.id).where(
                DirectChatParticipant.conversation_id == conversation_id,
                DirectChatParticipant.user_id == user.id if user else False,
            )
        )
        if user is None or membership is None:
            await websocket.close(code=4403, reason="Conversation access denied")
            return
        user_id = user.id
        user_name = user.name

    await direct_chat_manager.connect(conversation_id, user_id, websocket)
    try:
        while True:
            raw_message = await websocket.receive_text()
            try:
                message = json.loads(raw_message)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "ERROR", "payload": {"message": "Messages must be valid JSON."}})
                continue
            message_type = message.get("type")
            payload = message.get("payload") or {}
            if message_type == "PING":
                await websocket.send_json({"type": "PONG", "payload": {"at": datetime.now(timezone.utc).isoformat()}})
            elif message_type == "TYPING" and isinstance(payload.get("active"), bool):
                await direct_chat_manager.broadcast(
                    conversation_id,
                    {
                        "type": "TYPING",
                        "payload": {"user_id": str(user_id), "name": user_name, "active": payload["active"]},
                    },
                    exclude_user_id=user_id,
                )
            else:
                await websocket.send_json(
                    {"type": "ERROR", "payload": {"message": "Unsupported chat event."}}
                )
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Private chat WebSocket failed: conversation_id=%s user_id=%s", conversation_id, user_id)
    finally:
        direct_chat_manager.disconnect(conversation_id, user_id, websocket)

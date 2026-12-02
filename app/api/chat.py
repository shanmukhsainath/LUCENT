import json
import logging
import time
import base64
import binascii
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.api.dependencies import get_current_user
from app.core.security import decode_access_token, websocket_access_token
from app.database.session import SessionLocal, get_db
from app.models import ChatBlock as ChatBlockModel, ChatConnectionRequest as ConnectionModel
from app.models import DirectChatConversation, DirectChatParticipant, DirectMessage, Participant, User
from app.realtime.direct_chat_manager import direct_chat_manager
from app.realtime.manager import manager as meeting_manager
from app.schemas.chat import (
    ChatConversationUpdateRequest,
    ChatConversationCreateRequest,
    ChatConversationResponse,
    ChatGroupMemberRoleUpdateRequest,
    ChatGroupMembersRequest,
    ChatParticipantResponse,
    ChatUserResponse,
    ChatUserSearchResponse,
    DirectMessageCreateRequest,
    DirectMessageResponse,
    DirectMessageUpdateRequest,
    ConnectionRequestResponse,
    ConnectionRequestCreate,
)


router = APIRouter(prefix="/api/chat", tags=["private and group chat"])
websocket_router = APIRouter(tags=["private and group chat"])
logger = logging.getLogger(__name__)
_action_limits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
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
    if conversation.meeting_id and db.scalar(
        select(Participant.id).where(
            Participant.meeting_id == conversation.meeting_id,
            Participant.user_id == current_user.id,
            Participant.left_at.is_(None),
            Participant.access_revoked.is_(False),
        )
    ) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if conversation.kind == "direct":
        other = next((p.user_id for p in conversation.participants if p.user_id != current_user.id), None)
        if other is None or _blocked_between(db, current_user.id, other):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


def _conversation_response(conversation: DirectChatConversation, unread_count: int = 0) -> ChatConversationResponse:
    return ChatConversationResponse(
        id=conversation.id,
        kind=conversation.kind,
        title=conversation.title,
        description=conversation.description,
        updated_at=conversation.updated_at,
        participants=[
            ChatParticipantResponse(
                user_id=participant.user_id,
                name=participant.user.name,
                display_name=participant.user.display_name,
                last_read_at=participant.last_read_at,
                role=participant.role,
                username=participant.user.username,
                profile_picture_url=participant.user.profile_picture_url,
                is_online=direct_chat_manager.is_user_online(participant.user_id),
            )
            for participant in conversation.participants
        ],
        unread_count=unread_count,
    )


def _direct_pair(first: UUID, second: UUID) -> tuple[UUID, UUID]:
    pair = sorted((first, second))
    return pair[0], pair[1]


def _require_group_admin(
    conversation_id: UUID,
    current_user: User,
    db: Session,
) -> DirectChatConversation:
    db.scalar(
        select(DirectChatConversation.id)
        .where(DirectChatConversation.id == conversation_id)
        .with_for_update()
    )
    conversation = _authorized_conversation(conversation_id, current_user, db)
    if conversation.kind != "group":
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    membership = next(
        (member for member in conversation.participants if member.user_id == current_user.id),
        None,
    )
    if membership is None or membership.role != "admin":
        raise HTTPException(status_code=403, detail="Group administrator permission is required.")
    return conversation


async def _notify_conversation_members(
    conversation: DirectChatConversation,
    message: dict,
    *,
    exclude_user_id: UUID | None = None,
) -> None:
    await direct_chat_manager.notify_users(
        [participant.user_id for participant in conversation.participants],
        message,
        exclude_user_id=exclude_user_id,
    )


def _message_response(message: DirectMessage) -> DirectMessageResponse:
    return DirectMessageResponse(
        id=message.id,
        conversation_id=message.conversation_id,
        sender_id=message.sender_id,
        sender_name=message.sender.name,
        content=message.content,
        created_at=message.created_at,
        updated_at=message.updated_at,
        reply_to_id=message.reply_to_id,
        is_deleted=message.is_deleted,
        attachment_name=message.attachment_name,
        attachment_mime=message.attachment_mime,
        attachment_data=message.attachment_data,
    )


def _blocked_between(db: Session, first: UUID, second: UUID) -> bool:
    return db.scalar(select(ChatBlockModel.id).where(or_(
        (ChatBlockModel.blocker_id == first) & (ChatBlockModel.blocked_id == second),
        (ChatBlockModel.blocker_id == second) & (ChatBlockModel.blocked_id == first),
    ))) is not None


def _connected(db: Session, first: UUID, second: UUID) -> bool:
    request = db.scalar(select(ConnectionModel.id).where(
        ConnectionModel.status == "accepted",
        or_(
            (ConnectionModel.sender_id == first) & (ConnectionModel.recipient_id == second),
            (ConnectionModel.sender_id == second) & (ConnectionModel.recipient_id == first),
        ),
    ))
    return request is not None and not _blocked_between(db, first, second)


def _request_response(request: ConnectionModel, user: User, direction: str = "incoming") -> ConnectionRequestResponse:
    return ConnectionRequestResponse(
        id=request.id, status=request.status, created_at=request.created_at, direction=direction,
        user=ChatUserResponse(id=user.id, name=user.name, display_name=user.display_name,
                              username=user.username, profile_picture_url=user.profile_picture_url),
    )


def _enforce_rate_limit(user_id: UUID, action: str, limit: int, window: int) -> None:
    now = time.monotonic()
    events = _action_limits[(str(user_id), action)]
    while events and now - events[0] > window:
        events.popleft()
    if len(events) >= limit:
        raise HTTPException(status_code=429, detail="Too many requests. Please try again shortly.")
    events.append(now)


@router.get("/users", response_model=list[ChatUserSearchResponse])
def search_chat_users(
    current_user: CurrentUser,
    db: DbSession,
    query: str = Query(default="", max_length=120),
) -> list[ChatUserSearchResponse]:
    _enforce_rate_limit(current_user.id, "search", 20, 60)
    term = query.strip().lower()
    if len(term) < 3:
        return []
    escaped_term = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    users = db.scalars(
        select(User)
        .where(
            User.is_active.is_(True),
            User.id != current_user.id,
            or_(
                func.lower(User.email).like(f"%{escaped_term}%", escape="\\"),
                func.lower(User.username) == term,
            ),
            ~exists(select(ChatBlockModel.id).where(or_(
                (ChatBlockModel.blocker_id == current_user.id) & (ChatBlockModel.blocked_id == User.id),
                (ChatBlockModel.blocker_id == User.id) & (ChatBlockModel.blocked_id == current_user.id),
            ))),
        )
        .order_by(User.display_name)
        .limit(10)
    ).all()
    return [
        ChatUserSearchResponse(
            id=user.id,
            name=user.name,
            display_name=user.display_name,
            username=user.username,
            profile_picture_url=user.profile_picture_url,
            email=user.email,
            is_online=direct_chat_manager.is_user_online(user.id),
        )
        for user in users
    ]


@router.get("/connections", response_model=list[ChatUserResponse])
def list_connections(current_user: CurrentUser, db: DbSession) -> list[ChatUserResponse]:
    rows = db.scalars(select(ConnectionModel).where(
        ConnectionModel.status == "accepted",
        or_(ConnectionModel.sender_id == current_user.id, ConnectionModel.recipient_id == current_user.id),
    )).all()
    user_ids = [row.recipient_id if row.sender_id == current_user.id else row.sender_id for row in rows]
    users = db.scalars(select(User).where(User.id.in_(user_ids), User.is_active.is_(True))) if user_ids else []
    return [ChatUserResponse(id=u.id, name=u.name, display_name=u.display_name, username=u.username,
                             profile_picture_url=u.profile_picture_url) for u in users]


@router.get("/requests", response_model=list[ConnectionRequestResponse])
def list_connection_requests(current_user: CurrentUser, db: DbSession) -> list[ConnectionRequestResponse]:
    requests = db.scalars(select(ConnectionModel).where(
        ConnectionModel.status == "pending",
        or_(ConnectionModel.sender_id == current_user.id, ConnectionModel.recipient_id == current_user.id),
    ).order_by(ConnectionModel.created_at.desc())).all()
    output = []
    for row in requests:
        user = db.get(User, row.sender_id if row.recipient_id == current_user.id else row.recipient_id)
        if user and user.is_active:
            output.append(_request_response(row, user, "incoming" if row.recipient_id == current_user.id else "outgoing"))
    return output


@router.post("/requests", response_model=ConnectionRequestResponse, status_code=201)
def create_connection_request(payload: ConnectionRequestCreate, current_user: CurrentUser, db: DbSession):
    _enforce_rate_limit(current_user.id, "connection-request", 15, 3600)
    target = db.get(User, payload.user_id)
    if not target or not target.is_active or target.id == current_user.id:
        raise HTTPException(404, "User not found")
    if _blocked_between(db, current_user.id, target.id):
        raise HTTPException(403, "This user is unavailable")
    if _connected(db, current_user.id, target.id):
        raise HTTPException(409, "You are already connected")
    reverse = db.scalar(select(ConnectionModel).where(
        ConnectionModel.sender_id == target.id, ConnectionModel.recipient_id == current_user.id,
        ConnectionModel.status == "pending",
    ))
    if reverse:
        reverse.status = "accepted"
        db.commit()
        return _request_response(reverse, target, "incoming")
    row = db.scalar(select(ConnectionModel).where(
        ConnectionModel.sender_id == current_user.id, ConnectionModel.recipient_id == target.id,
    ))
    if row and row.status == "pending":
        raise HTTPException(409, "A request is already pending")
    if row:
        row.status = "pending"
    else:
        row = ConnectionModel(sender_id=current_user.id, recipient_id=target.id, status="pending")
        db.add(row)
    db.commit()
    db.refresh(row)
    return _request_response(row, target, "outgoing")


@router.post("/requests/{request_id}/{decision}", response_model=ConnectionRequestResponse)
def decide_connection_request(request_id: UUID, decision: str, current_user: CurrentUser, db: DbSession):
    if decision not in {"accept", "reject"}:
        raise HTTPException(404, "Request action not found")
    row = db.scalar(select(ConnectionModel).where(ConnectionModel.id == request_id,
        ConnectionModel.recipient_id == current_user.id, ConnectionModel.status == "pending"))
    if not row:
        raise HTTPException(404, "Pending request not found")
    sender = db.get(User, row.sender_id)
    if decision == "accept" and sender and _blocked_between(db, current_user.id, sender.id):
        raise HTTPException(403, "This user is blocked")
    row.status = "accepted" if decision == "accept" else "rejected"
    db.commit()
    return _request_response(row, sender)


@router.delete("/requests/{request_id}", status_code=204)
def cancel_connection_request(request_id: UUID, current_user: CurrentUser, db: DbSession):
    row = db.scalar(select(ConnectionModel).where(ConnectionModel.id == request_id,
        ConnectionModel.sender_id == current_user.id, ConnectionModel.status == "pending"))
    if not row:
        raise HTTPException(404, "Outgoing request not found")
    db.delete(row)
    db.commit()


@router.post("/users/{user_id}/block", status_code=204)
async def block_chat_user(user_id: UUID, current_user: CurrentUser, db: DbSession):
    if user_id == current_user.id or not db.get(User, user_id):
        raise HTTPException(404, "User not found")
    if not db.scalar(select(ChatBlockModel.id).where(ChatBlockModel.blocker_id == current_user.id,
                                                      ChatBlockModel.blocked_id == user_id)):
        db.add(ChatBlockModel(blocker_id=current_user.id, blocked_id=user_id))
    db.execute(delete(ConnectionModel).where(or_(
        (ConnectionModel.sender_id == current_user.id) & (ConnectionModel.recipient_id == user_id),
        (ConnectionModel.sender_id == user_id) & (ConnectionModel.recipient_id == current_user.id),
    )))
    db.commit()
    first, second = aliased(DirectChatParticipant), aliased(DirectChatParticipant)
    pairs = db.scalars(select(first.conversation_id).join(second,
        and_(first.conversation_id == second.conversation_id, first.user_id == current_user.id,
             second.user_id == user_id))).all()
    for conversation_id in pairs:
        await direct_chat_manager.close_user(conversation_id, current_user.id)
        await direct_chat_manager.close_user(conversation_id, user_id)


@router.delete("/users/{user_id}/block", status_code=204)
def unblock_chat_user(user_id: UUID, current_user: CurrentUser, db: DbSession):
    db.execute(delete(ChatBlockModel).where(ChatBlockModel.blocker_id == current_user.id,
                                            ChatBlockModel.blocked_id == user_id))
    db.commit()


@router.get("/blocks", response_model=list[ChatUserResponse])
def list_blocked_chat_users(current_user: CurrentUser, db: DbSession):
    ids = db.scalars(select(ChatBlockModel.blocked_id).where(ChatBlockModel.blocker_id == current_user.id)).all()
    if not ids:
        return []
    users = db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True))).all()
    return [ChatUserResponse(id=u.id, name=u.name, display_name=u.display_name, username=u.username,
                             profile_picture_url=u.profile_picture_url) for u in users]


@router.get("/conversations", response_model=list[ChatConversationResponse])
def list_chat_conversations(
    current_user: CurrentUser,
    db: DbSession,
) -> list[ChatConversationResponse]:
    conversations = db.scalars(
        select(DirectChatConversation)
        .join(DirectChatParticipant)
        .where(
            DirectChatParticipant.user_id == current_user.id,
            DirectChatConversation.meeting_id.is_(None),
        )
        .options(
            selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user)
        )
        .order_by(DirectChatConversation.updated_at.desc())
        .limit(100)
    ).unique().all()
    count_rows = db.execute(
        select(DirectChatParticipant.conversation_id, func.count(DirectMessage.id))
        .outerjoin(DirectMessage, and_(
            DirectMessage.conversation_id == DirectChatParticipant.conversation_id,
            DirectMessage.sender_id != current_user.id,
            DirectMessage.is_deleted.is_(False),
            or_(DirectChatParticipant.last_read_at.is_(None), DirectMessage.created_at > DirectChatParticipant.last_read_at),
        ))
        .where(DirectChatParticipant.user_id == current_user.id,
               DirectChatParticipant.conversation_id.in_([item.id for item in conversations]))
        .group_by(DirectChatParticipant.conversation_id)
    ).all() if conversations else []
    unread_by_conversation = dict(count_rows)
    latest_messages = []
    if conversations:
        latest = (
            select(
                DirectMessage.conversation_id.label("conversation_id"),
                DirectMessage.content.label("content"),
                DirectMessage.attachment_name.label("attachment_name"),
                DirectMessage.created_at.label("created_at"),
                func.row_number().over(
                    partition_by=DirectMessage.conversation_id,
                    order_by=(DirectMessage.created_at.desc(), DirectMessage.id.desc()),
                ).label("position"),
            )
            .where(DirectMessage.conversation_id.in_([item.id for item in conversations]))
            .subquery()
        )
        latest_messages = db.execute(
            select(latest.c.conversation_id, latest.c.content, latest.c.attachment_name, latest.c.created_at)
            .where(latest.c.position == 1)
        ).all()
    latest_by_conversation = {
        row.conversation_id: (row.content, row.attachment_name, row.created_at)
        for row in latest_messages
    }
    responses = []
    for item in conversations:
        response = _conversation_response(item, unread_by_conversation.get(item.id, 0))
        latest_message = latest_by_conversation.get(item.id)
        if latest_message:
            content, attachment_name, created_at = latest_message
            response.last_message_preview = content or (
                f"Attachment: {attachment_name}" if attachment_name else "Attachment"
            )
            response.last_message_at = created_at
        responses.append(response)
    return responses


@router.post(
    "/conversations",
    response_model=ChatConversationResponse,
)
async def create_chat_conversation(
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

    if any(_blocked_between(db, current_user.id, user_id) for user_id in participant_ids):
        raise HTTPException(status_code=403, detail="A selected user is unavailable.")
    pair_low = pair_high = None
    if kind_is_direct := len(participant_ids) == 1:
        pair_low, pair_high = _direct_pair(current_user.id, participant_ids[0])
        db.scalars(
            select(User.id)
            .where(User.id.in_([pair_low, pair_high]))
            .order_by(User.id)
            .with_for_update()
        ).all()
        existing = db.scalar(
            select(DirectChatConversation)
            .options(selectinload(DirectChatConversation.participants).selectinload(DirectChatParticipant.user))
            .where(
                DirectChatConversation.kind == "direct",
                DirectChatConversation.meeting_id.is_(None),
                DirectChatConversation.direct_user_low_id == pair_low,
                DirectChatConversation.direct_user_high_id == pair_high,
            )
        )
        if existing:
            return _conversation_response(existing)

    kind = "direct" if kind_is_direct else "group"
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
        description=payload.description.strip() if kind == "group" and payload.description else None,
        direct_user_low_id=pair_low if kind == "direct" else None,
        direct_user_high_id=pair_high if kind == "direct" else None,
    )
    conversation.participants = [
        DirectChatParticipant(
            user_id=user_id,
            role="admin" if kind == "group" and user_id == current_user.id else "member",
        )
        for user_id in [current_user.id, *participant_ids]
    ]
    db.add(conversation)
    db.commit()
    saved = db.scalar(_conversation_query(conversation.id))
    response = _conversation_response(saved)
    await _notify_conversation_members(
        saved,
        {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.patch("/conversations/{conversation_id}", response_model=ChatConversationResponse)
async def update_group_conversation(
    conversation_id: UUID,
    payload: ChatConversationUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    conversation = _require_group_admin(conversation_id, current_user, db)
    if conversation.meeting_id is not None:
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Provide a group name or description to update.")
    if "title" in changes:
        title = (changes["title"] or "").strip()
        if not title:
            raise HTTPException(status_code=422, detail="Group name cannot be empty.")
        conversation.title = title
    if "description" in changes:
        conversation.description = changes["description"].strip() if changes["description"] else None
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    saved = db.scalar(_conversation_query(conversation_id))
    response = _conversation_response(saved)
    await _notify_conversation_members(
        saved,
        {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.post("/conversations/{conversation_id}/members", response_model=ChatConversationResponse)
async def add_group_members(
    conversation_id: UUID,
    payload: ChatGroupMembersRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    conversation = _require_group_admin(conversation_id, current_user, db)
    if conversation.meeting_id is not None:
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    existing_ids = {member.user_id for member in conversation.participants}
    requested_ids = list(dict.fromkeys(user_id for user_id in payload.user_ids if user_id not in existing_ids))
    if not requested_ids:
        raise HTTPException(status_code=422, detail="Choose at least one new group member.")
    users = db.scalars(
        select(User).where(User.id.in_(requested_ids), User.is_active.is_(True))
    ).all()
    if len(users) != len(requested_ids):
        raise HTTPException(status_code=404, detail="One or more selected users are unavailable.")
    if any(_blocked_between(db, current_user.id, user_id) for user_id in requested_ids):
        raise HTTPException(status_code=403, detail="A selected user is unavailable.")
    db.add_all(
        DirectChatParticipant(conversation_id=conversation_id, user_id=user_id, role="member")
        for user_id in requested_ids
    )
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.expire(conversation, ["participants"])
    saved = db.scalar(_conversation_query(conversation_id))
    response = _conversation_response(saved)
    await _notify_conversation_members(
        saved,
        {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.patch(
    "/conversations/{conversation_id}/members/{user_id}",
    response_model=ChatConversationResponse,
)
async def update_group_member_role(
    conversation_id: UUID,
    user_id: UUID,
    payload: ChatGroupMemberRoleUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    conversation = _require_group_admin(conversation_id, current_user, db)
    if conversation.meeting_id is not None:
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    member = next((item for item in conversation.participants if item.user_id == user_id), None)
    if member is None:
        raise HTTPException(status_code=404, detail="Group member not found.")
    if member.role == "admin" and payload.role != "admin":
        admin_count = sum(item.role == "admin" for item in conversation.participants)
        if admin_count <= 1:
            raise HTTPException(status_code=409, detail="A group must have at least one administrator.")
    member.role = payload.role
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    saved = db.scalar(_conversation_query(conversation_id))
    response = _conversation_response(saved)
    await _notify_conversation_members(
        saved,
        {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.delete(
    "/conversations/{conversation_id}/members/{user_id}",
    response_model=ChatConversationResponse,
)
async def remove_group_member(
    conversation_id: UUID,
    user_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ChatConversationResponse:
    conversation = _require_group_admin(conversation_id, current_user, db)
    if conversation.meeting_id is not None:
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    if user_id == current_user.id:
        raise HTTPException(status_code=422, detail="Use the leave-group action to remove yourself.")
    member = next((item for item in conversation.participants if item.user_id == user_id), None)
    if member is None:
        raise HTTPException(status_code=404, detail="Group member not found.")
    if member.role == "admin" and not any(
        item.role == "admin" and item.user_id != user_id for item in conversation.participants
    ):
        raise HTTPException(status_code=409, detail="Promote another administrator before removing this member.")
    db.delete(member)
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.expire(conversation, ["participants"])
    saved = db.scalar(_conversation_query(conversation_id))
    response = _conversation_response(saved)
    await direct_chat_manager.close_user(conversation_id, user_id)
    await direct_chat_manager.notify_user(
        user_id,
        {"type": "CONVERSATION_REMOVED", "payload": {"conversation_id": str(conversation_id)}},
    )
    await _notify_conversation_members(
        saved,
        {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
    )
    return response


@router.post("/conversations/{conversation_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_group_conversation(
    conversation_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    db.scalar(
        select(DirectChatConversation.id)
        .where(DirectChatConversation.id == conversation_id)
        .with_for_update()
    )
    conversation = _authorized_conversation(conversation_id, current_user, db)
    if conversation.kind != "group" or conversation.meeting_id is not None:
        raise HTTPException(status_code=404, detail="Group conversation not found.")
    member = next((item for item in conversation.participants if item.user_id == current_user.id), None)
    if member is None:
        raise HTTPException(status_code=404, detail="Group member not found.")
    if member.role == "admin" and not any(
        item.role == "admin" and item.user_id != current_user.id for item in conversation.participants
    ):
        successor = min(
            (item for item in conversation.participants if item.user_id != current_user.id),
            key=lambda item: (item.created_at, str(item.user_id)),
            default=None,
        )
        if successor is not None:
            successor.role = "admin"
    db.delete(member)
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.expire(conversation, ["participants"])
    saved = db.scalar(_conversation_query(conversation_id))
    await direct_chat_manager.close_user(conversation_id, current_user.id)
    await direct_chat_manager.notify_user(
        current_user.id,
        {"type": "CONVERSATION_REMOVED", "payload": {"conversation_id": str(conversation_id)}},
    )
    if saved is not None:
        response = _conversation_response(saved)
        await _notify_conversation_members(
            saved,
            {"type": "CONVERSATION_UPSERTED", "payload": response.model_dump(mode="json")},
        )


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
        .order_by(DirectMessage.created_at.desc(), DirectMessage.id.desc())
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
    _enforce_rate_limit(current_user.id, "messages", 30, 60)
    content = payload.content.strip()
    has_attachment = bool(payload.attachment_data)
    if not content and not has_attachment:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Message cannot be empty.")
    attachment_name = attachment_mime = attachment_data = None
    if has_attachment:
        allowed_mime = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf", "text/plain"}
        mime = payload.attachment_mime or ""
        prefix = f"data:{mime};base64,"
        if mime not in allowed_mime or not payload.attachment_data.startswith(prefix) or not payload.attachment_name:
            raise HTTPException(status_code=422, detail="This attachment type is not supported.")
        try:
            decoded_attachment = base64.b64decode(payload.attachment_data[len(prefix):], validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=422, detail="Invalid attachment data.") from None
        if len(decoded_attachment) > 1_000_000:
            raise HTTPException(status_code=413, detail="Attachments must be 1 MB or smaller.")
        attachment_name = payload.attachment_name.replace("\\", "/").split("/")[-1][:255]
        attachment_mime = mime
        attachment_data = payload.attachment_data
    if payload.reply_to_id is not None:
        parent = db.scalar(select(DirectMessage.id).where(
            DirectMessage.id == payload.reply_to_id, DirectMessage.conversation_id == conversation_id,
        ))
        if parent is None:
            raise HTTPException(status_code=404, detail="Reply message not found")
    message = DirectMessage(
        conversation_id=conversation_id,
        sender_id=current_user.id,
        content=content,
        reply_to_id=payload.reply_to_id,
        attachment_name=attachment_name,
        attachment_mime=attachment_mime,
        attachment_data=attachment_data,
    )
    conversation.updated_at = datetime.now(timezone.utc)
    db.add(message)
    db.commit()
    db.refresh(message)
    db.refresh(message, attribute_names=["sender"])
    response = _message_response(message)
    active_meeting_members = None
    if conversation.meeting_id:
        active_meeting_members = set(
            db.scalars(
                select(Participant.user_id).where(
                    Participant.meeting_id == conversation.meeting_id,
                    Participant.user_id.in_([participant.user_id for participant in conversation.participants]),
                    Participant.left_at.is_(None),
                    Participant.access_revoked.is_(False),
                )
            ).all()
        )
    delivered = await direct_chat_manager.broadcast(
        conversation_id,
        {"type": "MESSAGE_CREATED", "payload": response.model_dump(mode="json")},
        include_user_ids=active_meeting_members,
    )
    if conversation.meeting_id is None:
        await _notify_conversation_members(
            conversation,
            {"type": "MESSAGE_CREATED", "payload": response.model_dump(mode="json")},
        )
    await direct_chat_manager.send_to_user(conversation_id, current_user.id, {
        "type": "MESSAGE_DELIVERY", "payload": {"id": str(message.id), "delivered": delivered > 0},
    })
    if conversation.meeting_id:
        for participant in conversation.participants:
            if (
                participant.user_id != current_user.id
                and participant.user_id in active_meeting_members
            ):
                await meeting_manager.send_to_user(
                    conversation.meeting_id,
                    participant.user_id,
                    {
                        "type": "PRIVATE_CHAT_MESSAGE",
                        "payload": {
                            "conversation_id": str(conversation_id),
                            "message_id": str(message.id),
                            "sender_id": str(current_user.id),
                            "sender_name": current_user.display_name or current_user.name,
                        },
                    },
                )
    return response


@router.patch("/conversations/{conversation_id}/messages/{message_id}", response_model=DirectMessageResponse)
async def edit_chat_message(conversation_id: UUID, message_id: UUID, payload: DirectMessageUpdateRequest,
                            current_user: CurrentUser, db: DbSession) -> DirectMessageResponse:
    conversation = _authorized_conversation(conversation_id, current_user, db)
    message = db.scalar(select(DirectMessage).where(DirectMessage.id == message_id,
        DirectMessage.conversation_id == conversation_id, DirectMessage.sender_id == current_user.id))
    if not message or message.is_deleted:
        raise HTTPException(404, "Message not found")
    content = payload.content.strip()
    if not content:
        raise HTTPException(422, "Message cannot be empty")
    message.content = content
    db.commit()
    db.refresh(message)
    db.refresh(message, attribute_names=["sender"])
    response = _message_response(message)
    await direct_chat_manager.broadcast(conversation_id, {"type": "MESSAGE_UPDATED", "payload": response.model_dump(mode="json")})
    if conversation.meeting_id is None:
        await _notify_conversation_members(
            conversation,
            {"type": "MESSAGE_UPDATED", "payload": response.model_dump(mode="json")},
        )
    return response


@router.delete("/conversations/{conversation_id}/messages/{message_id}", status_code=204)
async def delete_chat_message(conversation_id: UUID, message_id: UUID, current_user: CurrentUser,
                              db: DbSession) -> None:
    conversation = _authorized_conversation(conversation_id, current_user, db)
    message = db.scalar(select(DirectMessage).where(DirectMessage.id == message_id,
        DirectMessage.conversation_id == conversation_id, DirectMessage.sender_id == current_user.id))
    if not message:
        raise HTTPException(404, "Message not found")
    message.content = "This message was deleted."
    message.is_deleted = True
    message.attachment_name = None
    message.attachment_mime = None
    message.attachment_data = None
    db.commit()
    await direct_chat_manager.broadcast(conversation_id, {"type": "MESSAGE_DELETED", "payload": {"id": str(message_id)}})
    if conversation.meeting_id is None:
        await _notify_conversation_members(
            conversation,
            {"type": "MESSAGE_DELETED", "payload": {"id": str(message_id), "conversation_id": str(conversation_id)}},
        )


@router.post("/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_chat_read(
    conversation_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    conversation = _authorized_conversation(conversation_id, current_user, db)
    membership = db.scalar(
        select(DirectChatParticipant).where(
            DirectChatParticipant.conversation_id == conversation_id,
            DirectChatParticipant.user_id == current_user.id,
        )
    )
    membership.last_read_at = datetime.now(timezone.utc)
    db.commit()
    receipt = {
        "type": "READ_RECEIPT", "payload": {"user_id": str(current_user.id), "read_at": membership.last_read_at.isoformat()},
    }
    await direct_chat_manager.broadcast(conversation_id, receipt, exclude_user_id=current_user.id)
    if conversation.meeting_id is None:
        await _notify_conversation_members(conversation, receipt, exclude_user_id=current_user.id)


def _websocket_user(token: str, db: Session) -> User | None:
    try:
        user_id = decode_access_token(token)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
    user = db.get(User, user_id)
    return user if user and user.is_active else None


@websocket_router.websocket("/ws/messages")
async def messages_inbox_websocket(websocket: WebSocket) -> None:
    token = websocket_access_token(websocket, "meetmind-chat")
    if not token:
        await websocket.close(code=4401, reason="Authentication required")
        return
    with SessionLocal() as db:
        user = _websocket_user(token, db)
        if user is None:
            await websocket.close(code=4403, reason="Authentication required")
            return
        user_id = user.id

    await direct_chat_manager.connect_inbox(user_id, websocket, subprotocol="meetmind-chat")
    try:
        while True:
            try:
                message = json.loads(await websocket.receive_text())
            except json.JSONDecodeError:
                await websocket.send_json({"type": "ERROR", "payload": {"message": "Messages must be valid JSON."}})
                continue
            if message.get("type") == "PING":
                await websocket.send_json(
                    {"type": "PONG", "payload": {"at": datetime.now(timezone.utc).isoformat()}}
                )
            else:
                await websocket.send_json({"type": "ERROR", "payload": {"message": "Unsupported inbox event."}})
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Messaging inbox WebSocket failed: user_id=%s", user_id)
    finally:
        direct_chat_manager.disconnect_inbox(user_id, websocket)


@websocket_router.websocket("/ws/chat/{conversation_id}")
async def direct_chat_websocket(websocket: WebSocket, conversation_id: UUID) -> None:
    token = websocket_access_token(websocket, "meetmind-chat")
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
        chat_conversation = db.get(DirectChatConversation, conversation_id)
        if user is None or membership is None or chat_conversation is None:
            await websocket.close(code=4403, reason="Conversation access denied")
            return
        if chat_conversation.meeting_id and db.scalar(
            select(Participant.id).where(
                Participant.meeting_id == chat_conversation.meeting_id,
                Participant.user_id == user.id,
                Participant.left_at.is_(None),
                Participant.access_revoked.is_(False),
            )
        ) is None:
            await websocket.close(code=4403, reason="Conversation access denied")
            return
        if chat_conversation.kind == "direct":
            peer_id = db.scalar(select(DirectChatParticipant.user_id).where(
                DirectChatParticipant.conversation_id == conversation_id,
                DirectChatParticipant.user_id != user.id,
            ))
            if peer_id is None or _blocked_between(db, user.id, peer_id):
                await websocket.close(code=4403, reason="Conversation access denied")
                return
        meeting_id = chat_conversation.meeting_id
        user_id = user.id
        user_name = user.name

    already_connected_here = direct_chat_manager.is_connected(conversation_id, user_id)
    await direct_chat_manager.connect(conversation_id, user_id, websocket, subprotocol="meetmind-chat")
    with SessionLocal() as db:
        peer_ids = db.scalars(select(DirectChatParticipant.user_id).where(
            DirectChatParticipant.conversation_id == conversation_id,
            DirectChatParticipant.user_id != user_id,
        )).all()
        if meeting_id:
            active_peers = set(
                db.scalars(
                    select(Participant.user_id).where(
                        Participant.meeting_id == meeting_id,
                        Participant.user_id.in_(peer_ids),
                        Participant.left_at.is_(None),
                        Participant.access_revoked.is_(False),
                    )
                ).all()
            )
            peer_ids = [peer_id for peer_id in peer_ids if peer_id in active_peers]
        blocked_peers = {peer_id for peer_id in peer_ids if _blocked_between(db, user_id, peer_id)}
    if not already_connected_here:
        for peer_id in peer_ids:
            if peer_id not in blocked_peers:
                await direct_chat_manager.broadcast(conversation_id, {
                    "type": "PRESENCE", "payload": {"user_id": str(user_id), "online": True},
                }, exclude_user_id=user_id)
    last_typing_at = 0.0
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
                now = time.monotonic()
                if now - last_typing_at < 0.4:
                    continue
                last_typing_at = now
                active_member_ids = None
                if meeting_id:
                    with SessionLocal() as db:
                        active_member_ids = set(
                            db.scalars(
                                select(Participant.user_id).where(
                                    Participant.meeting_id == meeting_id,
                                    Participant.user_id.in_([user_id, *peer_ids]),
                                    Participant.left_at.is_(None),
                                    Participant.access_revoked.is_(False),
                                )
                            ).all()
                        )
                    if user_id not in active_member_ids:
                        await websocket.close(code=4403, reason="Meeting membership is no longer active")
                        break
                await direct_chat_manager.broadcast(
                    conversation_id,
                    {
                        "type": "TYPING",
                        "payload": {"user_id": str(user_id), "name": user_name, "active": payload["active"]},
                    },
                    exclude_user_id=user_id,
                    include_user_ids=active_member_ids,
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
        if not direct_chat_manager.is_user_online(user_id):
            await direct_chat_manager.broadcast(conversation_id, {
                "type": "PRESENCE", "payload": {"user_id": str(user_id), "online": False},
            }, exclude_user_id=user_id)

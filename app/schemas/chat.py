from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ChatUserResponse(BaseModel):
    id: UUID
    name: str
    display_name: str
    username: str | None = None
    profile_picture_url: str | None = None


class ChatUserSearchResponse(ChatUserResponse):
    email: str
    is_online: bool = False


class MeetingPrivateConversationRequest(BaseModel):
    recipient_id: UUID


class MeetingChatParticipantResponse(BaseModel):
    id: UUID
    name: str
    display_name: str
    profile_picture_url: str | None = None


class ConnectionRequestCreate(BaseModel):
    user_id: UUID


class ConnectionRequestResponse(BaseModel):
    id: UUID
    status: Literal["pending", "accepted", "rejected"]
    created_at: datetime
    direction: Literal["incoming", "outgoing"] = "incoming"
    user: ChatUserResponse


class ChatConversationCreateRequest(BaseModel):
    participant_ids: list[UUID] = Field(min_length=1, max_length=49)
    title: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class ChatConversationUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class ChatGroupMembersRequest(BaseModel):
    user_ids: list[UUID] = Field(min_length=1, max_length=49)


class ChatGroupMemberRoleUpdateRequest(BaseModel):
    role: Literal["admin", "member"]


class ChatParticipantResponse(BaseModel):
    user_id: UUID
    name: str
    display_name: str
    last_read_at: datetime | None
    role: Literal["admin", "member"] = "member"
    username: str | None = None
    profile_picture_url: str | None = None
    is_online: bool = False


class ChatConversationResponse(BaseModel):
    id: UUID
    kind: Literal["direct", "group"]
    title: str | None
    description: str | None = None
    updated_at: datetime
    participants: list[ChatParticipantResponse]
    unread_count: int = 0
    last_message_preview: str | None = None
    last_message_at: datetime | None = None


class DirectMessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    sender_id: UUID
    sender_name: str
    content: str
    created_at: datetime
    updated_at: datetime
    reply_to_id: UUID | None = None
    is_deleted: bool = False
    attachment_name: str | None = None
    attachment_mime: str | None = None
    attachment_data: str | None = None


class DirectMessageCreateRequest(BaseModel):
    content: str = Field(default="", max_length=2000)
    reply_to_id: UUID | None = None
    attachment_name: str | None = Field(default=None, max_length=255)
    attachment_mime: str | None = Field(default=None, max_length=100)
    attachment_data: str | None = Field(default=None, max_length=1_400_000)


class DirectMessageUpdateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)

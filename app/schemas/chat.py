from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ChatUserResponse(BaseModel):
    id: UUID
    name: str
    display_name: str


class ChatConversationCreateRequest(BaseModel):
    participant_ids: list[UUID] = Field(min_length=1, max_length=49)
    title: str | None = Field(default=None, max_length=120)


class ChatParticipantResponse(BaseModel):
    user_id: UUID
    name: str
    display_name: str
    last_read_at: datetime | None


class ChatConversationResponse(BaseModel):
    id: UUID
    kind: Literal["direct", "group"]
    title: str | None
    updated_at: datetime
    participants: list[ChatParticipantResponse]


class DirectMessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    sender_id: UUID
    sender_name: str
    content: str
    created_at: datetime


class DirectMessageCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)

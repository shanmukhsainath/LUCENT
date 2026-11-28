from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AIProviderOption(BaseModel):
    id: str
    name: str
    model: str
    available: bool


class AIProvidersResponse(BaseModel):
    configured: bool
    providers: list[AIProviderOption]
    message: str | None = None


class AIConversationCreateRequest(BaseModel):
    provider: str | None = Field(default=None, min_length=1, max_length=32)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, min_length=1, max_length=160)


class AIConversationUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)


class AIConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    provider: str
    model: str
    created_at: datetime
    updated_at: datetime


class AIMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    content: str
    created_at: datetime


class SendAIMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    client_message_id: UUID | None = None
    meeting_id: UUID | None = None
    include_meeting_context: bool = False


class AIChatTurnResponse(BaseModel):
    user_message: AIMessageResponse
    assistant_message: AIMessageResponse

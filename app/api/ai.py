from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models import AIConversation, AIConversationMessage, User
from app.schemas.ai import (
    AIChatTurnResponse,
    AIConversationCreateRequest,
    AIConversationResponse,
    AIMessageResponse,
    AIProvidersResponse,
    SendAIMessageRequest,
)
from app.services.ai_providers import (
    AIProviderError,
    get_ai_provider,
    get_provider_options,
)


router = APIRouter(prefix="/api/ai", tags=["AI chat"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
SYSTEM_PROMPT = (
    "You are Lucent, a helpful AI assistant. Be clear, concise, and honest about uncertainty. "
    "Do not claim to be human."
)
MAX_CONTEXT_CHARACTERS = 24000
MAX_CONTEXT_MESSAGES = 20


def _owned_conversation(conversation_id: UUID, current_user: User, db: Session) -> AIConversation:
    conversation = db.scalar(
        select(AIConversation).where(
            AIConversation.id == conversation_id,
            AIConversation.user_id == current_user.id,
        )
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


def _context_messages(messages: list[AIConversationMessage]) -> list[dict[str, str]]:
    context: list[dict[str, str]] = []
    remaining = MAX_CONTEXT_CHARACTERS
    for message in reversed(messages[-MAX_CONTEXT_MESSAGES:]):
        if remaining <= 0:
            break
        content = message.content
        if len(content) > remaining:
            content = content[-remaining:]
        context.append({"role": message.role, "content": content})
        remaining -= len(content)
    context.reverse()
    return [{"role": "system", "content": SYSTEM_PROMPT}, *context]


@router.get("/providers", response_model=AIProvidersResponse)
def list_ai_providers(current_user: CurrentUser) -> AIProvidersResponse:
    options = get_provider_options()
    configured = any(bool(option["available"]) for option in options)
    message = None
    if not options:
        message = "Configure LLM_PROVIDER and LLM_API_KEY on the API server to enable AI chat."
    elif not configured:
        message = "Set LLM_API_KEY on the API server to enable the configured AI provider."
    return AIProvidersResponse(configured=configured, providers=options, message=message)


@router.get("/conversations", response_model=list[AIConversationResponse])
def list_conversations(current_user: CurrentUser, db: DbSession) -> list[AIConversation]:
    return list(
        db.scalars(
            select(AIConversation)
            .where(AIConversation.user_id == current_user.id)
            .order_by(AIConversation.updated_at.desc())
            .limit(50)
        ).all()
    )


@router.post(
    "/conversations",
    response_model=AIConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    payload: AIConversationCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> AIConversation:
    try:
        provider = get_ai_provider(payload.provider, payload.model)
    except AIProviderError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    title = (payload.title or "New conversation").strip() or "New conversation"
    conversation = AIConversation(
        user_id=current_user.id,
        title=title,
        provider=provider.provider_id,
        model=provider.model,
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[AIMessageResponse],
)
def list_conversation_messages(
    conversation_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[AIConversationMessage]:
    _owned_conversation(conversation_id, current_user, db)
    return list(
        db.scalars(
            select(AIConversationMessage)
            .where(AIConversationMessage.conversation_id == conversation_id)
            .order_by(AIConversationMessage.created_at.asc(), AIConversationMessage.id.asc())
        ).all()
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AIChatTurnResponse,
)
async def send_message(
    conversation_id: UUID,
    payload: SendAIMessageRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> AIChatTurnResponse:
    conversation = _owned_conversation(conversation_id, current_user, db)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Message cannot be empty")

    try:
        provider = get_ai_provider(conversation.provider, conversation.model)
    except AIProviderError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    user_message = AIConversationMessage(
        conversation_id=conversation.id,
        role="user",
        content=content,
    )
    if conversation.title == "New conversation":
        conversation.title = content[:160]
    conversation.updated_at = datetime.now(timezone.utc)
    db.add(user_message)
    db.commit()
    db.refresh(user_message)

    history = list(
        db.scalars(
            select(AIConversationMessage)
            .where(AIConversationMessage.conversation_id == conversation.id)
            .order_by(AIConversationMessage.created_at.desc(), AIConversationMessage.id.desc())
            .limit(MAX_CONTEXT_MESSAGES)
        ).all()
    )
    history.reverse()
    prompt = _context_messages(history)
    db.commit()
    try:
        answer = await provider.complete(prompt)
    except AIProviderError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    assistant_message = AIConversationMessage(
        conversation_id=conversation.id,
        role="assistant",
        content=answer,
    )
    db.add(assistant_message)
    db.commit()
    db.refresh(assistant_message)
    return AIChatTurnResponse(
        user_message=AIMessageResponse.model_validate(user_message),
        assistant_message=AIMessageResponse.model_validate(assistant_message),
    )

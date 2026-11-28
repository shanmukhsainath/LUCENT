import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.api.meetings import get_authorized_meeting
from app.models import (AIConversation, AIConversationMessage, MEETING_CONTROLLER_ROLES,
                       MeetingTopic, Participant, ParticipantRole, Summary, Task, Transcript, User)
from app.schemas.ai import (
    AIChatTurnResponse,
    AIConversationCreateRequest,
    AIConversationResponse,
    AIConversationUpdateRequest,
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
    "You are MeetMind AI, an intelligent AI assistant integrated into the MeetMind collaboration and video meeting platform.\n\n"
    "You help users with general questions, programming and technical concepts, meeting preparation, meeting summaries, "
    "task generation, professional communication, productivity, and collaboration. Give accurate, friendly, clear, "
    "and structured responses. Explain complicated concepts in simple language.\n\n"
    "When meeting context is provided, answer using that context and distinguish between information from the meeting "
    "and general knowledge. Never invent meeting information or claim to have accessed data that was not provided. "
    "Do not claim to be human."
)
MAX_CONTEXT_CHARACTERS = 24000
MAX_CONTEXT_MESSAGES = 20
logger = logging.getLogger(__name__)
_request_limits: dict[str, deque[float]] = defaultdict(deque)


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


def _meeting_context(meeting_id: UUID, current_user: User, db: Session) -> str:
    meeting = get_authorized_meeting(meeting_id, current_user, db)
    role = db.scalar(select(Participant.role).where(
        Participant.meeting_id == meeting_id, Participant.user_id == current_user.id,
        Participant.left_at.is_(None),
    ))
    if role is None and meeting.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="You do not have permission to use this meeting context.")
    sections = [f"Meeting title: {meeting.title}"]
    summary = db.scalar(select(Summary).where(Summary.meeting_id == meeting_id))
    if summary:
        sections.append(f"Saved meeting summary:\n{summary.content[:8000]}")
    topic_query = select(MeetingTopic).where(MeetingTopic.meeting_id == meeting_id)
    if role not in MEETING_CONTROLLER_ROLES:
        topic_query = topic_query.where(MeetingTopic.is_published.is_(True))
    topics = db.scalars(topic_query.order_by(MeetingTopic.created_at).limit(40)).all()
    if topics:
        sections.append("Meeting topics:\n" + "\n".join(f"- {topic.title}: {topic.description or ''}" for topic in topics)[:5000])
    task_query = select(Task).where(Task.meeting_id == meeting_id)
    if role not in MEETING_CONTROLLER_ROLES:
        task_query = task_query.where((Task.assignee_id == current_user.id) | Task.assignee_id.is_(None))
    tasks = db.scalars(task_query.order_by(Task.created_at).limit(40)).all()
    if tasks:
        sections.append("Meeting action items:\n" + "\n".join(f"- {task.title} ({task.status.value})" for task in tasks)[:5000])
    # Match the transcript route's participant-only access. Host/controller roles must
    # not receive transcript text through this AI endpoint.
    if role is not None and role not in MEETING_CONTROLLER_ROLES:
        transcripts = db.scalars(select(Transcript).where(Transcript.meeting_id == meeting_id)
                                 .order_by(Transcript.sequence_number).limit(200)).all()
        if transcripts:
            sections.append("Meeting transcript:\n" + "\n".join(item.content for item in transcripts)[:12000])
    return ("User explicitly requested this authorized meeting context. Use only the supplied details:\n"
            + "\n\n".join(sections))[:16000]


def _limit_ai_requests(user_id: UUID) -> None:
    now = time.monotonic()
    requests = _request_limits[str(user_id)]
    while requests and now - requests[0] > 60:
        requests.popleft()
    if len(requests) >= 20:
        raise HTTPException(status_code=429, detail="AI chat rate limit reached. Wait a minute and try again.")
    requests.append(now)


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _store_assistant(db: Session, conversation: AIConversation, content: str, client_id: str | None):
    existing = None
    if client_id:
        existing = db.scalar(select(AIConversationMessage).where(
            AIConversationMessage.conversation_id == conversation.id,
            AIConversationMessage.client_message_id == client_id,
            AIConversationMessage.role == "assistant",
        ))
    if existing:
        return existing
    message = AIConversationMessage(conversation_id=conversation.id, role="assistant", content=content,
                                    client_message_id=client_id)
    db.add(message)
    db.commit()
    db.refresh(message)
    return message


@router.get("/providers", response_model=AIProvidersResponse)
def list_ai_providers(current_user: CurrentUser) -> AIProvidersResponse:
    options = get_provider_options()
    configured = any(bool(option["available"]) for option in options)
    message = None
    if not options:
        message = "Configure GROQ_API_KEY on the API server to enable MeetMind AI chat."
    elif not configured:
        message = "Set GROQ_API_KEY on the API server to enable MeetMind AI chat."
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


@router.patch("/conversations/{conversation_id}", response_model=AIConversationResponse)
def rename_conversation(conversation_id: UUID, payload: AIConversationUpdateRequest,
                       current_user: CurrentUser, db: DbSession) -> AIConversation:
    conversation = _owned_conversation(conversation_id, current_user, db)
    conversation.title = payload.title.strip()
    if not conversation.title:
        raise HTTPException(status_code=422, detail="Conversation title cannot be empty")
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: UUID, current_user: CurrentUser, db: DbSession) -> None:
    conversation = _owned_conversation(conversation_id, current_user, db)
    db.delete(conversation)
    db.commit()


@router.delete("/conversations/{conversation_id}/messages", status_code=status.HTTP_204_NO_CONTENT)
def clear_conversation(conversation_id: UUID, current_user: CurrentUser, db: DbSession) -> None:
    conversation = _owned_conversation(conversation_id, current_user, db)
    db.execute(delete(AIConversationMessage).where(AIConversationMessage.conversation_id == conversation.id))
    conversation.title = "New conversation"
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()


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
    stream: bool = False,
):
    conversation = _owned_conversation(conversation_id, current_user, db)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Message cannot be empty")
    _limit_ai_requests(current_user.id)
    meeting_context = None
    if payload.include_meeting_context:
        if payload.meeting_id is None:
            raise HTTPException(status_code=422, detail="Select a meeting before including meeting context")
        meeting_context = _meeting_context(payload.meeting_id, current_user, db)

    try:
        provider = get_ai_provider(conversation.provider, conversation.model)
    except AIProviderError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    client_id = str(payload.client_message_id) if payload.client_message_id else None
    user_message = None
    assistant_message = None
    if client_id:
        user_message = db.scalar(select(AIConversationMessage).where(
            AIConversationMessage.conversation_id == conversation.id,
            AIConversationMessage.role == "user",
            AIConversationMessage.client_message_id == client_id,
        ))
        assistant_message = db.scalar(select(AIConversationMessage).where(
            AIConversationMessage.conversation_id == conversation.id,
            AIConversationMessage.role == "assistant",
            AIConversationMessage.client_message_id == client_id,
        ))
        if user_message and user_message.content != content:
            raise HTTPException(status_code=409, detail="This message identifier was already used for different content")
    if user_message is None:
        user_message = AIConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content=content,
            client_message_id=client_id,
        )
        if conversation.title == "New conversation":
            conversation.title = content[:160]
        conversation.updated_at = datetime.now(timezone.utc)
        db.add(user_message)
        db.commit()
        db.refresh(user_message)
    user_response = AIMessageResponse.model_validate(user_message)

    if assistant_message:
        turn = AIChatTurnResponse(user_message=user_response,
                                  assistant_message=AIMessageResponse.model_validate(assistant_message))
        if not stream:
            return turn

        async def replay_saved_turn():
            yield _sse("user", user_response.model_dump(mode="json"))
            yield _sse("delta", {"text": assistant_message.content})
            yield _sse("done", AIMessageResponse.model_validate(assistant_message).model_dump(mode="json"))

        return StreamingResponse(replay_saved_turn(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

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
    if meeting_context:
        prompt.insert(-1, {"role": "system", "content": meeting_context})

    if stream:
        async def stream_response():
            output: list[str] = []
            yield _sse("user", user_response.model_dump(mode="json"))
            try:
                stream_method = getattr(provider, "stream", None)
                if stream_method is None:
                    answer = await provider.complete(prompt)
                    for part in answer.split(" "):
                        token = part + " "
                        output.append(token)
                        yield _sse("delta", {"text": token})
                else:
                    async for token in stream_method(prompt):
                        if token:
                            output.append(token)
                            yield _sse("delta", {"text": token})
                answer = "".join(output).strip()
                if not answer:
                    raise AIProviderError("Groq returned an empty response.")
                saved = _store_assistant(db, conversation, answer, client_id)
                yield _sse("done", AIMessageResponse.model_validate(saved).model_dump(mode="json"))
            except asyncio.CancelledError:
                partial = "".join(output).strip()
                if partial:
                    _store_assistant(db, conversation, partial, client_id)
                raise
            except AIProviderError as error:
                logger.warning("AI stream failed: status=%s", error.status_code)
                yield _sse("error", {"detail": str(error), "status": error.status_code})
            except Exception as error:
                logger.exception("AI stream failed unexpectedly: type=%s", type(error).__name__)
                yield _sse("error", {"detail": "The AI response could not be completed. Try again.", "status": 502})

        return StreamingResponse(stream_response(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    try:
        answer = await provider.complete(prompt)
    except AIProviderError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    assistant_message = _store_assistant(db, conversation, answer, client_id)
    return AIChatTurnResponse(
        user_message=AIMessageResponse.model_validate(user_message),
        assistant_message=AIMessageResponse.model_validate(assistant_message),
    )

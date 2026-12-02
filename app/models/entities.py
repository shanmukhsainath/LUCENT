import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class MeetingStatus(str, enum.Enum):
    scheduled = "scheduled"
    live = "live"
    completed = "completed"
    cancelled = "cancelled"


class ParticipantRole(str, enum.Enum):
    host = "host"
    co_host = "co_host"
    presenter = "presenter"
    participant = "participant"
    viewer = "viewer"


MEETING_CONTROLLER_ROLES = frozenset({ParticipantRole.host, ParticipantRole.co_host, ParticipantRole.presenter})


class TaskStatus(str, enum.Enum):
    open = "open"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"


class TaskPriority(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    urgent = "urgent"


class DocumentStatus(str, enum.Enum):
    uploaded = "uploaded"
    processing = "processing"
    ready = "ready"
    failed = "failed"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    username: Mapped[str | None] = mapped_column(String(40), unique=True, index=True)
    profile_picture_url: Mapped[str | None] = mapped_column(String(512))
    professional_title: Mapped[str | None] = mapped_column(String(120))
    organization: Mapped[str | None] = mapped_column(String(160))
    department: Mapped[str | None] = mapped_column(String(120))
    bio: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(32))
    portfolio_url: Mapped[str | None] = mapped_column(String(512))
    linkedin_url: Mapped[str | None] = mapped_column(String(512))
    github_url: Mapped[str | None] = mapped_column(String(512))
    preferred_language: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_meetings: Mapped[list["Meeting"]] = relationship(back_populates="creator")
    participations: Mapped[list["Participant"]] = relationship(back_populates="user")
    assigned_tasks: Mapped[list["Task"]] = relationship(
        back_populates="assignee", foreign_keys="Task.assignee_id"
    )
    ai_conversations: Mapped[list["AIConversation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    chat_conversation_memberships: Mapped[list["DirectChatParticipant"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    sent_direct_messages: Mapped[list["DirectMessage"]] = relationship(back_populates="sender")
    received_call_invitations: Mapped[list["CallInvitation"]] = relationship(
        back_populates="invited_user",
        cascade="all, delete-orphan",
        foreign_keys="CallInvitation.invited_user_id",
    )


class Meeting(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meetings"

    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    language: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    meeting_type: Mapped[str] = mapped_column(String(32), default="online", nullable=False)
    status: Mapped[MeetingStatus] = mapped_column(
        Enum(MeetingStatus, name="meeting_status"), default=MeetingStatus.scheduled, nullable=False
    )
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    privacy_mode: Mapped[str] = mapped_column(String(32), default="private", nullable=False)

    creator: Mapped[User] = relationship(back_populates="created_meetings")
    participants: Mapped[list["Participant"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    transcripts: Mapped[list["Transcript"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    notes: Mapped[list["Note"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    documents: Mapped[list["Document"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    summary: Mapped["Summary | None"] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", uselist=False
    )
    questions: Mapped[list["Question"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    scheduled_questions: Mapped[list["MeetingQuestion"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    topics: Mapped[list["MeetingTopic"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    settings: Mapped["MeetingSettings | None"] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", uselist=False
    )
    chat_messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    access_requests: Mapped[list["MeetingAccessRequest"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    call_invitations: Mapped[list["CallInvitation"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )


class MeetingSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meeting_settings"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    camera_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    microphone_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_camera_toggle: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allow_microphone_toggle: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    auto_task_detection: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    speech_source_language: Mapped[str] = mapped_column(String(10), default="en", server_default="en", nullable=False)
    speech_target_language: Mapped[str] = mapped_column(String(10), default="en", server_default="en", nullable=False)
    agora_chat_room_id: Mapped[str | None] = mapped_column(String(128))
    agora_whiteboard_uuid: Mapped[str | None] = mapped_column(String(128))
    agora_whiteboard_closed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    agora_whiteboard_shared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    agora_whiteboard_allow_participant_editing: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    agora_whiteboard_allow_participant_export: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    agora_ai_agent_id: Mapped[str | None] = mapped_column(String(128))

    meeting: Mapped[Meeting] = relationship(back_populates="settings")


class ChatMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_messages"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="chat_messages")
    sender: Mapped[User] = relationship()


class DirectChatConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "direct_chat_conversations"
    __table_args__ = (
        CheckConstraint("kind IN ('direct', 'group')", name="kind_valid"),
        CheckConstraint(
            "(kind = 'group' AND direct_user_low_id IS NULL AND direct_user_high_id IS NULL) "
            "OR (kind = 'direct' AND direct_user_low_id IS NOT NULL "
            "AND direct_user_high_id IS NOT NULL AND direct_user_low_id < direct_user_high_id)",
            name="ck_direct_chat_conversations_private_pair",
        ),
        Index("ix_direct_chat_conversations_updated_at", "updated_at"),
        Index(
            "uq_direct_chat_conversations_private_pair",
            "direct_user_low_id",
            "direct_user_high_id",
            unique=True,
            postgresql_where=text("kind = 'direct' AND meeting_id IS NULL"),
        ),
    )

    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    meeting_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    direct_user_low_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    direct_user_high_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)

    creator: Mapped[User] = relationship(foreign_keys=[created_by_id])
    participants: Mapped[list["DirectChatParticipant"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    messages: Mapped[list["DirectMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class DirectChatParticipant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "direct_chat_participants"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'member')", name="ck_direct_chat_participants_role_valid"),
        UniqueConstraint("conversation_id", "user_id", name="uq_direct_chat_participants_conversation_user"),
        Index("ix_direct_chat_participants_user_id", "user_id"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("direct_chat_conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="member", server_default=text("'member'"), nullable=False)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    conversation: Mapped[DirectChatConversation] = relationship(back_populates="participants")
    user: Mapped[User] = relationship(back_populates="chat_conversation_memberships")


class DirectMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "direct_messages"
    __table_args__ = (
        Index("ix_direct_messages_conversation_created_at", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("direct_chat_conversations.id", ondelete="CASCADE"), nullable=False
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("direct_messages.id", ondelete="SET NULL"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attachment_name: Mapped[str | None] = mapped_column(String(255))
    attachment_mime: Mapped[str | None] = mapped_column(String(100))
    attachment_data: Mapped[str | None] = mapped_column(Text)

    conversation: Mapped[DirectChatConversation] = relationship(back_populates="messages")
    sender: Mapped[User] = relationship(back_populates="sent_direct_messages")


class ChatConnectionRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_connection_requests"
    __table_args__ = (
        UniqueConstraint("sender_id", "recipient_id", name="uq_chat_connection_request_pair"),
        CheckConstraint("sender_id <> recipient_id", name="ck_chat_connection_no_self"),
        Index("ix_chat_connection_requests_recipient_status", "recipient_id", "status"),
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    sender: Mapped[User] = relationship(foreign_keys=[sender_id])
    recipient: Mapped[User] = relationship(foreign_keys=[recipient_id])


class ChatBlock(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_blocks"
    __table_args__ = (
        UniqueConstraint("blocker_id", "blocked_id", name="uq_chat_block_pair"),
        CheckConstraint("blocker_id <> blocked_id", name="ck_chat_block_no_self"),
    )
    blocker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    blocked_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


class AIConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ai_conversations"
    __table_args__ = (Index("ix_ai_conversations_user_updated_at", "user_id", "updated_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(
        String(160),
        default="New conversation",
        server_default="New conversation",
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)

    user: Mapped[User] = relationship(back_populates="ai_conversations")
    messages: Mapped[list["AIConversationMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="AIConversationMessage.created_at"
    )


class AIConversationMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ai_conversation_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="role_valid"),
        UniqueConstraint("conversation_id", "client_message_id", "role", name="uq_ai_messages_idempotency_role"),
        Index("ix_ai_conversation_messages_conversation_created", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    client_message_id: Mapped[str | None] = mapped_column(String(36))

    conversation: Mapped[AIConversation] = relationship(back_populates="messages")


class Participant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "participants"
    __table_args__ = (UniqueConstraint("meeting_id", "user_id", name="uq_participants_meeting_user"),)

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[ParticipantRole] = mapped_column(
        Enum(ParticipantRole, name="participant_role"), default=ParticipantRole.participant, nullable=False
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="participants")
    user: Mapped[User] = relationship(back_populates="participations")


class MeetingAccessRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meeting_access_requests"
    __table_args__ = (
        UniqueConstraint("meeting_id", "requester_id", name="uq_meeting_access_requests_meeting_requester"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    meeting: Mapped[Meeting] = relationship(back_populates="access_requests")
    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class CallInvitation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "call_invitations"
    __table_args__ = (
        UniqueConstraint("meeting_id", "invited_user_id", name="uq_call_invitations_meeting_invited_user"),
        CheckConstraint(
            "status IN ('ringing', 'accepted', 'rejected', 'cancelled')",
            name="status_valid",
        ),
        Index("ix_call_invitations_invitee_status_created", "invited_user_id", "status", "created_at"),
    )

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False)
    invited_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    invited_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ringing", nullable=False)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    meeting: Mapped[Meeting] = relationship(back_populates="call_invitations")
    invited_user: Mapped[User] = relationship(
        back_populates="received_call_invitations",
        foreign_keys=[invited_user_id],
    )
    invited_by: Mapped[User] = relationship(foreign_keys=[invited_by_id])


class Transcript(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transcripts"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    speaker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    original_content: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    target_language: Mapped[str | None] = mapped_column(String(10))
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confidence: Mapped[float | None] = mapped_column()
    task_detection_status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="transcripts")


class Note(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "notes"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str | None] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    canvas_data: Mapped[dict | None] = mapped_column(JSONB)

    meeting: Mapped[Meeting] = relationship(back_populates="notes")


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "documents"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, name="document_status"), default=DocumentStatus.uploaded, nullable=False
    )
    extracted_text: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)

    meeting: Mapped[Meeting] = relationship(back_populates="documents")


class Task(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tasks"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, name="task_status"), default=TaskStatus.open, nullable=False
    )
    priority: Mapped[TaskPriority] = mapped_column(
        Enum(TaskPriority, name="task_priority"), default=TaskPriority.medium, nullable=False
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_transcript_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("transcripts.id", ondelete="SET NULL")
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    ai_detected: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    ai_confidence: Mapped[float | None] = mapped_column()
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    meeting: Mapped[Meeting] = relationship(back_populates="tasks")
    assignee: Mapped[User | None] = relationship(
        back_populates="assigned_tasks", foreign_keys=[assignee_id]
    )
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])


class Summary(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "summaries"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    topics: Mapped[list | None] = mapped_column(JSONB)
    key_points: Mapped[list | None] = mapped_column(JSONB)
    decisions: Mapped[list | None] = mapped_column(JSONB)
    action_items: Mapped[list | None] = mapped_column(JSONB)
    questions: Mapped[list | None] = mapped_column(JSONB)
    deadlines: Mapped[list | None] = mapped_column(JSONB)
    important_moments: Mapped[list | None] = mapped_column(JSONB)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    meeting: Mapped[Meeting] = relationship(back_populates="summary")


class Question(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "questions"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    asked_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    answer_source: Mapped[str | None] = mapped_column(String(32))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    meeting: Mapped[Meeting] = relationship(back_populates="questions")


class MeetingQuestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meeting_questions"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    scheduled_offset_seconds: Mapped[int | None] = mapped_column(Integer)
    answer_duration_seconds: Mapped[int | None] = mapped_column(Integer)
    show_before_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    manually_activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    meeting: Mapped[Meeting] = relationship(back_populates="scheduled_questions")
    answers: Mapped[list["MeetingQuestionAnswer"]] = relationship(
        back_populates="question", cascade="all, delete-orphan"
    )


class MeetingQuestionAnswer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meeting_question_answers"
    __table_args__ = (
        UniqueConstraint("question_id", "participant_id", name="uq_meeting_question_answers_question_participant"),
    )

    question_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meeting_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    participant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    question: Mapped[MeetingQuestion] = relationship(back_populates="answers")
    participant: Mapped[User] = relationship()


class MeetingTopic(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "meeting_topics"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_important: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    meeting: Mapped[Meeting] = relationship(back_populates="topics")

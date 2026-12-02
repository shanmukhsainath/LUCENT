"""Persist whiteboard access and link direct conversations to meetings.

Revision ID: 0020_whiteboard_sharing_meeting_chat
Revises: 0019_meeting_speech_languages
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0020_whiteboard_sharing_meeting_chat"
down_revision: Union[str, None] = "0019_meeting_speech_languages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meeting_settings",
        sa.Column("agora_whiteboard_shared", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "meeting_settings",
        sa.Column(
            "agora_whiteboard_allow_participant_editing",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.add_column(
        "direct_chat_conversations",
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_direct_chat_conversations_meeting_id_meetings",
        "direct_chat_conversations",
        "meetings",
        ["meeting_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_direct_chat_conversations_meeting_id",
        "direct_chat_conversations",
        ["meeting_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_direct_chat_conversations_meeting_id", table_name="direct_chat_conversations")
    op.drop_constraint(
        "fk_direct_chat_conversations_meeting_id_meetings",
        "direct_chat_conversations",
        type_="foreignkey",
    )
    op.drop_column("direct_chat_conversations", "meeting_id")
    op.drop_column("meeting_settings", "agora_whiteboard_allow_participant_editing")
    op.drop_column("meeting_settings", "agora_whiteboard_shared")

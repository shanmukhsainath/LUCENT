"""Persist Agora Chat, Whiteboard, and AI agent state per meeting.

Revision ID: 0009_agora_meeting_products
Revises: 0008_scheduled_questions
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0009_agora_meeting_products"
down_revision: Union[str, None] = "0008_scheduled_questions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("meeting_settings", sa.Column("agora_chat_room_id", sa.String(length=128), nullable=True))
    op.add_column("meeting_settings", sa.Column("agora_whiteboard_uuid", sa.String(length=128), nullable=True))
    op.add_column(
        "meeting_settings",
        sa.Column("agora_whiteboard_closed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("meeting_settings", sa.Column("agora_ai_agent_id", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("meeting_settings", "agora_ai_agent_id")
    op.drop_column("meeting_settings", "agora_whiteboard_closed")
    op.drop_column("meeting_settings", "agora_whiteboard_uuid")
    op.drop_column("meeting_settings", "agora_chat_room_id")

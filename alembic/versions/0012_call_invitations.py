"""Add persisted voice and video call invitations.

Revision ID: 0012_call_invitations
Revises: 0011_ai_conversations
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0012_call_invitations"
down_revision: Union[str, None] = "0011_ai_conversations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "call_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invited_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invited_by_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ringing"),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('ringing', 'accepted', 'rejected', 'cancelled')",
            name="ck_call_invitations_status_valid",
        ),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_call_invitations"),
        sa.UniqueConstraint(
            "meeting_id",
            "invited_user_id",
            name="uq_call_invitations_meeting_invited_user",
        ),
    )
    op.create_index(
        "ix_call_invitations_invitee_status_created",
        "call_invitations",
        ["invited_user_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_call_invitations_invitee_status_created", table_name="call_invitations")
    op.drop_table("call_invitations")

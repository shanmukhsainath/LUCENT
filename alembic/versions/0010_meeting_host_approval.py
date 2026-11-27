"""Add host approval for private meeting access.

Revision ID: 0010_meeting_host_approval
Revises: 0009_agora_meeting_products
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0010_meeting_host_approval"
down_revision: Union[str, None] = "0009_agora_meeting_products"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "participants",
        sa.Column("access_revoked", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "meeting_access_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requester_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("decided_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_meeting_access_requests"),
        sa.UniqueConstraint(
            "meeting_id",
            "requester_id",
            name="uq_meeting_access_requests_meeting_requester",
        ),
    )
    op.create_index("ix_meeting_access_requests_meeting_id", "meeting_access_requests", ["meeting_id"])
    op.create_index("ix_meeting_access_requests_requester_id", "meeting_access_requests", ["requester_id"])


def downgrade() -> None:
    op.drop_index("ix_meeting_access_requests_requester_id", table_name="meeting_access_requests")
    op.drop_index("ix_meeting_access_requests_meeting_id", table_name="meeting_access_requests")
    op.drop_table("meeting_access_requests")
    op.drop_column("participants", "access_revoked")

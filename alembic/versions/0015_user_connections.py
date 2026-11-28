"""Add user connections and controls for direct messaging."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0015_user_connections"
down_revision: Union[str, None] = "0014_meeting_controller_roles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.String(length=40), nullable=True))
    op.add_column("users", sa.Column("profile_picture_url", sa.String(length=512), nullable=True))
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.add_column("direct_messages", sa.Column("reply_to_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("direct_messages", sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("direct_messages", sa.Column("attachment_name", sa.String(length=255), nullable=True))
    op.add_column("direct_messages", sa.Column("attachment_mime", sa.String(length=100), nullable=True))
    op.add_column("direct_messages", sa.Column("attachment_data", sa.Text(), nullable=True))
    op.create_foreign_key("fk_direct_messages_reply_to_id_direct_messages", "direct_messages", "direct_messages", ["reply_to_id"], ["id"], ondelete="SET NULL")
    op.create_table(
        "chat_connection_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sender_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("sender_id <> recipient_id", name="ck_chat_connection_no_self"),
        sa.ForeignKeyConstraint(["sender_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recipient_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sender_id", "recipient_id", name="uq_chat_connection_request_pair"),
    )
    op.create_index("ix_chat_connection_requests_recipient_status", "chat_connection_requests", ["recipient_id", "status"])
    op.create_table(
        "chat_blocks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("blocker_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("blocked_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("blocker_id <> blocked_id", name="ck_chat_block_no_self"),
        sa.ForeignKeyConstraint(["blocker_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["blocked_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("blocker_id", "blocked_id", name="uq_chat_block_pair"),
    )


def downgrade() -> None:
    op.drop_table("chat_blocks")
    op.drop_index("ix_chat_connection_requests_recipient_status", table_name="chat_connection_requests")
    op.drop_table("chat_connection_requests")
    op.drop_constraint("fk_direct_messages_reply_to_id_direct_messages", "direct_messages", type_="foreignkey")
    op.drop_column("direct_messages", "is_deleted")
    op.drop_column("direct_messages", "attachment_data")
    op.drop_column("direct_messages", "attachment_mime")
    op.drop_column("direct_messages", "attachment_name")
    op.drop_column("direct_messages", "reply_to_id")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_column("users", "profile_picture_url")
    op.drop_column("users", "username")

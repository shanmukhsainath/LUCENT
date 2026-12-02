"""Add group management and canonical private conversation pairs.

Revision ID: 0021_messaging_group_management
Revises: 0020_whiteboard_sharing_meeting_chat
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0021_messaging_group_management"
down_revision: Union[str, None] = "0020_whiteboard_sharing_meeting_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "direct_chat_conversations",
        sa.Column("description", sa.Text(), nullable=True),
    )
    op.add_column(
        "direct_chat_conversations",
        sa.Column("direct_user_low_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "direct_chat_conversations",
        sa.Column("direct_user_high_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_direct_chat_conversations_direct_user_low_id_users",
        "direct_chat_conversations",
        "users",
        ["direct_user_low_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_direct_chat_conversations_direct_user_high_id_users",
        "direct_chat_conversations",
        "users",
        ["direct_user_high_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "direct_chat_participants",
        sa.Column("role", sa.String(length=16), server_default="member", nullable=False),
    )
    op.execute(
        """
        WITH direct_pairs AS (
            SELECT c.id AS conversation_id, array_agg(p.user_id ORDER BY p.user_id) AS members
            FROM direct_chat_conversations AS c
            JOIN direct_chat_participants AS p ON p.conversation_id = c.id
            WHERE c.kind = 'direct'
            GROUP BY c.id
            HAVING count(*) = 2
        )
        UPDATE direct_chat_conversations AS c
        SET direct_user_low_id = direct_pairs.members[1],
            direct_user_high_id = direct_pairs.members[2]
        FROM direct_pairs
        WHERE c.id = direct_pairs.conversation_id
        """
    )
    op.execute(
        """
        UPDATE direct_chat_participants AS p
        SET role = 'admin'
        FROM direct_chat_conversations AS c
        WHERE c.id = p.conversation_id
          AND c.kind = 'group'
          AND p.user_id = c.created_by_id
        """
    )
    op.execute(
        """
        WITH first_members AS (
            SELECT p.id,
                   row_number() OVER (PARTITION BY p.conversation_id ORDER BY p.created_at, p.id) AS position
            FROM direct_chat_participants AS p
            JOIN direct_chat_conversations AS c ON c.id = p.conversation_id
            WHERE c.kind = 'group'
              AND NOT EXISTS (
                  SELECT 1
                  FROM direct_chat_participants AS admins
                  WHERE admins.conversation_id = p.conversation_id
                    AND admins.role = 'admin'
              )
        )
        UPDATE direct_chat_participants AS p
        SET role = 'admin'
        FROM first_members
        WHERE p.id = first_members.id
          AND first_members.position = 1
        """
    )
    op.create_check_constraint(
        "ck_direct_chat_conversations_private_pair",
        "direct_chat_conversations",
        "(kind = 'group' AND direct_user_low_id IS NULL AND direct_user_high_id IS NULL) "
        "OR (kind = 'direct' AND direct_user_low_id IS NOT NULL "
        "AND direct_user_high_id IS NOT NULL AND direct_user_low_id < direct_user_high_id)",
    )
    op.create_check_constraint(
        "ck_direct_chat_participants_role_valid",
        "direct_chat_participants",
        "role IN ('admin', 'member')",
    )
    op.create_index(
        "uq_direct_chat_conversations_private_pair",
        "direct_chat_conversations",
        ["direct_user_low_id", "direct_user_high_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'direct' AND meeting_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_direct_chat_conversations_private_pair",
        table_name="direct_chat_conversations",
    )
    op.drop_constraint(
        "ck_direct_chat_participants_role_valid",
        "direct_chat_participants",
        type_="check",
    )
    op.drop_constraint(
        "ck_direct_chat_conversations_private_pair",
        "direct_chat_conversations",
        type_="check",
    )
    op.drop_column("direct_chat_participants", "role")
    op.drop_constraint(
        "fk_direct_chat_conversations_direct_user_high_id_users",
        "direct_chat_conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_direct_chat_conversations_direct_user_low_id_users",
        "direct_chat_conversations",
        type_="foreignkey",
    )
    op.drop_column("direct_chat_conversations", "direct_user_high_id")
    op.drop_column("direct_chat_conversations", "direct_user_low_id")
    op.drop_column("direct_chat_conversations", "description")

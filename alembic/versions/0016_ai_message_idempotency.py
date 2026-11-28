"""Add client request IDs for idempotent AI turns."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0016_ai_message_idempotency"
down_revision: Union[str, None] = "0015_user_connections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ai_conversation_messages", sa.Column("client_message_id", sa.String(length=36), nullable=True))
    # Unique indexes are supported by both PostgreSQL and SQLite. SQLite
    # cannot add a table constraint with ALTER TABLE.
    op.create_index(
        "uq_ai_messages_idempotency_role",
        "ai_conversation_messages",
        ["conversation_id", "client_message_id", "role"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_ai_messages_idempotency_role", table_name="ai_conversation_messages")
    op.drop_column("ai_conversation_messages", "client_message_id")

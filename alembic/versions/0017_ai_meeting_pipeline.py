"""Add AI task detection metadata and meeting controls."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0017_ai_meeting_pipeline"
down_revision: Union[str, None] = "0016_ai_message_idempotency"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("meeting_settings", sa.Column("auto_task_detection", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("transcripts", sa.Column("task_detection_status", sa.String(length=16), server_default="pending", nullable=False))
    op.add_column("tasks", sa.Column("created_by_id", sa.Uuid(), nullable=True))
    op.add_column("tasks", sa.Column("ai_detected", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("tasks", sa.Column("ai_confidence", sa.Float(), nullable=True))
    op.add_column("tasks", sa.Column("needs_confirmation", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_foreign_key("fk_tasks_created_by_id_users", "tasks", "users", ["created_by_id"], ["id"], ondelete="SET NULL")
    op.create_check_constraint(
        "ck_transcripts_task_detection_status",
        "transcripts",
        "task_detection_status IN ('pending', 'processing', 'processed', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transcripts_task_detection_status", "transcripts", type_="check")
    op.drop_constraint("fk_tasks_created_by_id_users", "tasks", type_="foreignkey")
    op.drop_column("tasks", "needs_confirmation")
    op.drop_column("tasks", "ai_confidence")
    op.drop_column("tasks", "ai_detected")
    op.drop_column("tasks", "created_by_id")
    op.drop_column("transcripts", "task_detection_status")
    op.drop_column("meeting_settings", "auto_task_detection")

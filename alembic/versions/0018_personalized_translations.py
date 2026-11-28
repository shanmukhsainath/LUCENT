"""Store translations per meeting recipient and retain processing status."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0018_personalized_translations"
down_revision: Union[str, None] = "0017_ai_meeting_pipeline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("uq_translations_transcript_language", "translations", type_="unique")
    op.add_column("translations", sa.Column("recipient_id", sa.Uuid(), nullable=True))
    op.add_column("translations", sa.Column("status", sa.String(length=16), server_default="complete", nullable=False))
    op.add_column("translations", sa.Column("error_message", sa.Text(), nullable=True))
    op.create_foreign_key("fk_translations_recipient_id_users", "translations", "users", ["recipient_id"], ["id"], ondelete="CASCADE")
    op.create_unique_constraint("uq_translations_transcript_recipient_language", "translations", ["transcript_id", "recipient_id", "target_language"])
    op.create_check_constraint("ck_translations_status", "translations", "status IN ('pending', 'complete', 'failed')")


def downgrade() -> None:
    op.drop_constraint("ck_translations_status", "translations", type_="check")
    op.drop_constraint("uq_translations_transcript_recipient_language", "translations", type_="unique")
    op.drop_constraint("fk_translations_recipient_id_users", "translations", type_="foreignkey")
    op.drop_column("translations", "error_message")
    op.drop_column("translations", "status")
    op.drop_column("translations", "recipient_id")
    op.create_unique_constraint("uq_translations_transcript_language", "translations", ["transcript_id", "target_language"])

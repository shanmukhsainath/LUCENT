"""Add source and target languages for meeting speech."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0019_meeting_speech_languages"
down_revision: Union[str, None] = "0018_personalized_translations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("meeting_settings", sa.Column("speech_source_language", sa.String(length=10), server_default="en", nullable=False))
    op.add_column("meeting_settings", sa.Column("speech_target_language", sa.String(length=10), server_default="en", nullable=False))
    op.add_column("transcripts", sa.Column("original_content", sa.Text(), nullable=True))
    op.add_column("transcripts", sa.Column("target_language", sa.String(length=10), nullable=True))


def downgrade() -> None:
    op.drop_column("transcripts", "target_language")
    op.drop_column("transcripts", "original_content")
    op.drop_column("meeting_settings", "speech_target_language")
    op.drop_column("meeting_settings", "speech_source_language")

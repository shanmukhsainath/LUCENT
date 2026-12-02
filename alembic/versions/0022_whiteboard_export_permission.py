"""Add a separate host-controlled whiteboard export permission."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0022_whiteboard_export_permission"
down_revision: Union[str, None] = "0021_messaging_group_management"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "meeting_settings",
        sa.Column(
            "agora_whiteboard_allow_participant_export",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("meeting_settings", "agora_whiteboard_allow_participant_export")

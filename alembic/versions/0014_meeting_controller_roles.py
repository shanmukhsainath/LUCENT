"""Add co-host and presenter meeting roles."""
from typing import Sequence, Union

from alembic import op


revision: str = "0014_meeting_controller_roles"
down_revision: Union[str, None] = "0013_direct_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE participant_role ADD VALUE IF NOT EXISTS 'co_host'")
    op.execute("ALTER TYPE participant_role ADD VALUE IF NOT EXISTS 'presenter'")


def downgrade() -> None:
    # PostgreSQL enum values are intentionally retained to avoid data-loss during downgrade.
    pass

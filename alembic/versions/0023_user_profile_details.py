"""Add optional professional and contact details to user profiles."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0023_user_profile_details"
down_revision: Union[str, None] = "0022_whiteboard_export_permission"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("professional_title", sa.String(length=120), nullable=True))
    op.add_column("users", sa.Column("organization", sa.String(length=160), nullable=True))
    op.add_column("users", sa.Column("department", sa.String(length=120), nullable=True))
    op.add_column("users", sa.Column("bio", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("phone", sa.String(length=32), nullable=True))
    op.add_column("users", sa.Column("portfolio_url", sa.String(length=512), nullable=True))
    op.add_column("users", sa.Column("linkedin_url", sa.String(length=512), nullable=True))
    op.add_column("users", sa.Column("github_url", sa.String(length=512), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "github_url")
    op.drop_column("users", "linkedin_url")
    op.drop_column("users", "portfolio_url")
    op.drop_column("users", "phone")
    op.drop_column("users", "bio")
    op.drop_column("users", "department")
    op.drop_column("users", "organization")
    op.drop_column("users", "professional_title")

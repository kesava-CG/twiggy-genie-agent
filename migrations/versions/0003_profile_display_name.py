"""Add an optional profile display name for the spoken welcome.

Revision ID: 0003_profile_display_name
Revises: 0002_genie_state
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_profile_display_name"
down_revision: str | Sequence[str] | None = "0002_genie_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("profiles", sa.Column("display_name", sa.String(length=80), nullable=True))


def downgrade() -> None:
    op.drop_column("profiles", "display_name")

"""focus score version on calibrations (review of step 7: the score changed scale)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Calibrations already on the PC hold a raw-variance focus score: version 1.
    with op.batch_alter_table("calibrations") as batch:
        batch.add_column(
            sa.Column("focus_version", sa.Integer(), nullable=False, server_default="1")
        )


def downgrade() -> None:
    with op.batch_alter_table("calibrations") as batch:
        batch.drop_column("focus_version")

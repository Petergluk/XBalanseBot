"""Add target_activity_ids column to scheduled_broadcasts for multi-activity broadcasts

Revision ID: l7a8b9c0d1e2
Revises: k6f7a8b9c0d1
Create Date: 2026-12-20 02:55:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'l7a8b9c0d1e2'
down_revision: Union[str, None] = 'k6f7a8b9c0d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE scheduled_broadcasts
            ADD COLUMN IF NOT EXISTS target_activity_ids TEXT DEFAULT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE scheduled_broadcasts
            DROP COLUMN IF EXISTS target_activity_ids;
        """
    )

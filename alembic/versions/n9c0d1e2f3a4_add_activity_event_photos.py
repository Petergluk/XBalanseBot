"""Add optional photo_id cover columns to activities and events

Revision ID: n9c0d1e2f3a4
Revises: m8b9c0d1e2f3
Create Date: 2026-12-20 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'n9c0d1e2f3a4'
down_revision: Union[str, None] = 'm8b9c0d1e2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE activities
            ADD COLUMN IF NOT EXISTS photo_id TEXT DEFAULT NULL;
        ALTER TABLE events
            ADD COLUMN IF NOT EXISTS photo_id TEXT DEFAULT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE events
            DROP COLUMN IF EXISTS photo_id;
        ALTER TABLE activities
            DROP COLUMN IF EXISTS photo_id;
        """
    )

"""Add hidden auto-delivery link column to offers

Revision ID: q2f3a4b5c6d7
Revises: p1e2f3a4b5c6
Create Date: 2026-12-30 11:20:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'q2f3a4b5c6d7'
down_revision: Union[str, None] = 'p1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE offers
            ADD COLUMN IF NOT EXISTS delivery_link TEXT DEFAULT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE offers
            DROP COLUMN IF EXISTS delivery_link;
        """
    )

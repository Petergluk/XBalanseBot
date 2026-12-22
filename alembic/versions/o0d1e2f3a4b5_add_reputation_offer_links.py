"""Link transactions and deal_reviews to offers without cascade deletion

Revision ID: o0d1e2f3a4b5
Revises: n9c0d1e2f3a4
Create Date: 2026-12-22 11:40:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'o0d1e2f3a4b5'
down_revision: Union[str, None] = 'n9c0d1e2f3a4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Намеренно без ON DELETE CASCADE: отзывы должны сохраняться за продавцом даже после удаления товара.
    op.execute(
        """
        ALTER TABLE transactions
            ADD COLUMN IF NOT EXISTS offer_id INTEGER DEFAULT NULL;
        ALTER TABLE deal_reviews
            ADD COLUMN IF NOT EXISTS offer_id INTEGER DEFAULT NULL;
        ALTER TABLE deal_reviews
            ADD COLUMN IF NOT EXISTS offer_chat_id BIGINT DEFAULT NULL;
        ALTER TABLE deal_reviews
            ADD COLUMN IF NOT EXISTS offer_message_id BIGINT DEFAULT NULL;
        CREATE INDEX IF NOT EXISTS idx_deal_reviews_offer_id
            ON deal_reviews (offer_id)
            WHERE offer_id IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS idx_deal_reviews_offer_id;
        ALTER TABLE deal_reviews
            DROP COLUMN IF EXISTS offer_message_id,
            DROP COLUMN IF EXISTS offer_chat_id,
            DROP COLUMN IF EXISTS offer_id;
        ALTER TABLE transactions
            DROP COLUMN IF EXISTS offer_id;
        """
    )

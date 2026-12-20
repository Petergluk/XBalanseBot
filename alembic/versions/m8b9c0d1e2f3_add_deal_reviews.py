"""Add fulfilled_at to transactions and create deal_reviews table

Revision ID: m8b9c0d1e2f3
Revises: l7a8b9c0d1e2
Create Date: 2026-12-20 09:05:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'm8b9c0d1e2f3'
down_revision: Union[str, None] = 'l7a8b9c0d1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE transactions
            ADD COLUMN IF NOT EXISTS fulfilled_at TIMESTAMPTZ DEFAULT NULL;
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_transactions_purchase_unfulfilled
            ON transactions (from_user_id, to_user_id, created_at DESC)
            WHERE type = 'purchase' AND fulfilled_at IS NULL;
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS deal_reviews (
            id SERIAL PRIMARY KEY,
            transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id) ON DELETE CASCADE,
            buyer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            seller_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            offer_title TEXT NOT NULL,
            review_text TEXT NOT NULL,
            hashtag VARCHAR(100) NOT NULL DEFAULT 'feedback',
            group_message_id BIGINT DEFAULT NULL,
            reward_amount NUMERIC(18, 4) NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_deal_reviews_seller_created
            ON deal_reviews (seller_id, created_at DESC);
        """
    )
    op.execute(
        """
        ALTER TABLE deal_reviews ENABLE ROW LEVEL SECURITY;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE ALL ON TABLE deal_reviews FROM anon;
                REVOKE ALL ON SEQUENCE deal_reviews_id_seq FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE ALL ON TABLE deal_reviews FROM authenticated;
                REVOKE ALL ON SEQUENCE deal_reviews_id_seq FROM authenticated;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS deal_reviews;")
    op.execute("DROP INDEX IF EXISTS idx_transactions_purchase_unfulfilled;")
    op.execute("ALTER TABLE transactions DROP COLUMN IF EXISTS fulfilled_at;")

"""Add Schulze preferential voting support (poll_type + mj_poll_rankings)

Revision ID: k6f7a8b9c0d1
Revises: j5e6f7a8b9c0
Create Date: 2026-12-19 15:00:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'k6f7a8b9c0d1'
down_revision: Union[str, None] = 'j5e6f7a8b9c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE mj_polls
            ADD COLUMN IF NOT EXISTS poll_type VARCHAR(16) NOT NULL DEFAULT 'mj';

        CREATE TABLE IF NOT EXISTS mj_poll_rankings (
            poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
            option_id INTEGER NOT NULL REFERENCES mj_poll_options(id) ON DELETE CASCADE,
            voter_telegram_id BIGINT NOT NULL,
            rank_pos SMALLINT NOT NULL CHECK (rank_pos >= 1),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (poll_id, option_id, voter_telegram_id)
        );

        CREATE INDEX IF NOT EXISTS idx_mj_poll_rankings_poll_voter
            ON mj_poll_rankings (poll_id, voter_telegram_id);

        ALTER TABLE public.mj_poll_rankings ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.mj_poll_rankings FROM anon;';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.mj_poll_rankings FROM authenticated;';
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS mj_poll_rankings;
        ALTER TABLE mj_polls DROP COLUMN IF EXISTS poll_type;
        """
    )

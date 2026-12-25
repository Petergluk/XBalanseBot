"""Add timezone-aware availability heatmap polls (avail_scope + avail_poll_responses + user_availability_tz)

Revision ID: p1e2f3a4b5c6
Revises: o0d1e2f3a4b5
Create Date: 2026-12-25 12:00:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'p1e2f3a4b5c6'
down_revision: Union[str, None] = 'o0d1e2f3a4b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE mj_polls
            ADD COLUMN IF NOT EXISTS avail_scope VARCHAR(16) NOT NULL DEFAULT 'weekend';

        CREATE TABLE IF NOT EXISTS user_availability_tz (
            user_telegram_id BIGINT PRIMARY KEY,
            utc_offset_hours SMALLINT NOT NULL CHECK (utc_offset_hours BETWEEN -12 AND 14),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS avail_poll_responses (
            poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
            voter_telegram_id BIGINT NOT NULL,
            utc_offset_hours SMALLINT NOT NULL CHECK (utc_offset_hours BETWEEN -12 AND 14),
            sat_mask INTEGER NOT NULL DEFAULT 0,
            sun_mask INTEGER NOT NULL DEFAULT 0,
            wd_mask INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (poll_id, voter_telegram_id)
        );

        CREATE INDEX IF NOT EXISTS idx_avail_poll_responses_poll
            ON avail_poll_responses (poll_id);

        ALTER TABLE public.user_availability_tz ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.avail_poll_responses ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.user_availability_tz FROM anon;';
                EXECUTE 'REVOKE ALL ON TABLE public.avail_poll_responses FROM anon;';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.user_availability_tz FROM authenticated;';
                EXECUTE 'REVOKE ALL ON TABLE public.avail_poll_responses FROM authenticated;';
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS avail_poll_responses;
        DROP TABLE IF EXISTS user_availability_tz;
        ALTER TABLE mj_polls DROP COLUMN IF EXISTS avail_scope;
        """
    )

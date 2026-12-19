"""Add Majority Judgment polls tables with Supabase RLS

Revision ID: j5e6f7a8b9c0
Revises: i4d5e6f7a8b9
Create Date: 2026-12-19 11:05:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'j5e6f7a8b9c0'
down_revision: Union[str, None] = 'i4d5e6f7a8b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mj_polls (
            id SERIAL PRIMARY KEY,
            creator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            description TEXT DEFAULT NULL,
            is_anonymous BOOLEAN NOT NULL DEFAULT TRUE,
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            group_chat_id BIGINT DEFAULT NULL,
            group_thread_id BIGINT DEFAULT NULL,
            group_message_id BIGINT DEFAULT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            closed_at TIMESTAMPTZ DEFAULT NULL
        );

        CREATE TABLE IF NOT EXISTS mj_poll_options (
            id SERIAL PRIMARY KEY,
            poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS mj_poll_votes (
            poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
            option_id INTEGER NOT NULL REFERENCES mj_poll_options(id) ON DELETE CASCADE,
            voter_telegram_id BIGINT NOT NULL,
            grade SMALLINT NOT NULL CHECK (grade BETWEEN 1 AND 5),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (poll_id, option_id, voter_telegram_id)
        );

        CREATE INDEX IF NOT EXISTS idx_mj_poll_options_poll_pos
            ON mj_poll_options (poll_id, position);
        CREATE INDEX IF NOT EXISTS idx_mj_poll_votes_poll_voter
            ON mj_poll_votes (poll_id, voter_telegram_id);

        ALTER TABLE public.mj_polls ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.mj_poll_options ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.mj_poll_votes ENABLE ROW LEVEL SECURITY;

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.mj_polls, public.mj_poll_options, public.mj_poll_votes FROM anon;';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon;';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE public.mj_polls, public.mj_poll_options, public.mj_poll_votes FROM authenticated;';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;';
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS mj_poll_votes;
        DROP TABLE IF EXISTS mj_poll_options;
        DROP TABLE IF EXISTS mj_polls;
        """
    )

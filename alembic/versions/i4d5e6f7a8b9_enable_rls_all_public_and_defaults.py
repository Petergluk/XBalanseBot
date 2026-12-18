"""Enable RLS on all public tables, revoke anon/authenticated grants, and lock default privileges

Revision ID: i4d5e6f7a8b9
Revises: h3c4d5e6f7a8
Create Date: 2026-12-18 16:40:00.000000
"""
from typing import Sequence, Union
from alembic import op

revision: str = 'i4d5e6f7a8b9'
down_revision: Union[str, None] = 'h3c4d5e6f7a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Закрывает предупреждения Supabase:
      - rls_disabled_in_public (включает RLS на всех таблицах public, включая новые таблицы
        user_invites, user_invite_claims, event_schedule_overrides, activity_passes, event_prepayments и alembic_version)
      - sensitive_columns_exposed (отзывает все права у ролей PostgREST anon/authenticated
        на текущие и будущие таблицы/последовательности схемы public)

    Бот подключается напрямую через PostgreSQL (DATABASE_URL, роль владельца postgres с BYPASSRLS),
    поэтому его работа полностью сохраняется.
    """
    op.execute(
        """
        DO $$
        DECLARE
            r RECORD;
        BEGIN
            FOR r IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public') LOOP
                EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', r.tablename);
            END LOOP;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon;';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon;';
                EXECUTE 'REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM anon;';
                BEGIN
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon;';
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon;';
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON ROUTINES FROM anon;';
                EXCEPTION WHEN insufficient_privilege THEN
                    NULL;
                END;
            END IF;

            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM authenticated;';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;';
                EXECUTE 'REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM authenticated;';
                BEGIN
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM authenticated;';
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM authenticated;';
                    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON ROUTINES FROM authenticated;';
                EXCEPTION WHEN insufficient_privilege THEN
                    NULL;
                END;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    # Намеренно не снимаем RLS и не возвращаем публичный доступ anon/authenticated.
    pass

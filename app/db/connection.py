# app/db/connection.py
import asyncio
import logging
from psycopg_pool import AsyncConnectionPool
from app.lexicon import LEXICON_RU
from app.db.base import BaseRepository

logger = logging.getLogger(__name__)

class ConnectionManager(BaseRepository):
    """Класс для управления подключением и инициализации структуры базы данных."""

    async def initialize(self, max_retries: int = 5):
        """Инициализирует пул соединений и структуру базы данных с повторными попытками."""
        logger.info("Initializing database connection pool...")
        for attempt in range(max_retries):
            try:
                self.pool = AsyncConnectionPool(self.conninfo, open=False, max_size=10)
                await self.pool.open()
                logger.info("Connection pool opened successfully.")
                await self.init_db()
                return
            except Exception as e:
                if attempt == max_retries - 1:
                    logger.error("Failed to initialize database after several attempts.")
                    raise
                logger.warning(f"Database connection failed, retrying in {2 ** attempt} seconds... ({e})")
                await asyncio.sleep(2 ** attempt)

    async def close(self):
        """Закрывает пул соединений."""
        if self.pool:
            await self.pool.close()
            logger.info("Database connection pool closed.")

    async def init_db(self):
        """Инициализирует начальные записи (таблицы теперь управляются Alembic)."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                # Системные записи
                await cur.execute("""
                    INSERT INTO users (id, telegram_id, username)
                    VALUES (0, 0, 'fund')
                    ON CONFLICT (id) DO NOTHING
                """)
                await cur.execute("""
                    INSERT INTO activities (id, name, description, is_active)
                    VALUES (1, 'Общие события', 'Это открытые встречи и общесистемные события, на которые автоматически подписаны все участники сообщества.', TRUE)
                    ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description, is_active = EXCLUDED.is_active
                """)

                # Автоматическая миграция для открытых событий и двойной цены (по подписке / разово)
                await cur.execute("""
                    ALTER TABLE events
                    ADD COLUMN IF NOT EXISTS allow_manual_registration BOOLEAN NOT NULL DEFAULT FALSE,
                    ADD COLUMN IF NOT EXISTS single_cost NUMERIC(12, 2) DEFAULT NULL
                """)

                # Автоматическая миграция для закрытого клуба и одноразовых инвайтов
                await cur.execute("""
                    ALTER TABLE users
                    ADD COLUMN IF NOT EXISTS invited_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS user_invites (
                        id SERIAL PRIMARY KEY,
                        token VARCHAR(64) UNIQUE NOT NULL,
                        inviter_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        claimed_by_telegram_id BIGINT DEFAULT NULL,
                        used_by_user_id INTEGER DEFAULT NULL REFERENCES users(id) ON DELETE SET NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        used_at TIMESTAMPTZ DEFAULT NULL
                    )
                """)
                await cur.execute("""
                    ALTER TABLE user_invites
                    ADD COLUMN IF NOT EXISTS max_uses INTEGER NOT NULL DEFAULT 1,
                    ADD COLUMN IF NOT EXISTS uses_count INTEGER NOT NULL DEFAULT 0
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS user_invite_claims (
                        invite_id INTEGER NOT NULL REFERENCES user_invites(id) ON DELETE CASCADE,
                        claimed_by_telegram_id BIGINT NOT NULL,
                        used_by_user_id INTEGER DEFAULT NULL REFERENCES users(id) ON DELETE SET NULL,
                        claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        used_at TIMESTAMPTZ DEFAULT NULL,
                        PRIMARY KEY (invite_id, claimed_by_telegram_id)
                    )
                """)

                await cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_reminder_minutes INTEGER DEFAULT NULL")
                await cur.execute("ALTER TABLE offers ADD COLUMN IF NOT EXISTS offer_type VARCHAR(16) NOT NULL DEFAULT 'offer'")
                await cur.execute("ALTER TABLE offers ADD COLUMN IF NOT EXISTS initial_quantity INTEGER DEFAULT NULL")
                await cur.execute("ALTER TABLE offers ADD COLUMN IF NOT EXISTS delivery_link TEXT DEFAULT NULL")
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS event_schedule_overrides (
                        id SERIAL PRIMARY KEY,
                        event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                        original_date DATE NOT NULL,
                        new_datetime TIMESTAMPTZ DEFAULT NULL,
                        is_cancelled BOOLEAN NOT NULL DEFAULT FALSE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (event_id, original_date)
                    )
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS activity_passes (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        activity_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
                        remaining_sessions INTEGER NOT NULL DEFAULT 0 CHECK (remaining_sessions >= 0),
                        total_purchased INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (user_id, activity_id)
                    )
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS event_prepayments (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                        target_date DATE NOT NULL,
                        amount NUMERIC(12, 2) NOT NULL,
                        is_used BOOLEAN NOT NULL DEFAULT FALSE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        UNIQUE (user_id, event_id, target_date)
                    )
                """)

                await cur.execute("""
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
                    )
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS mj_poll_options (
                        id SERIAL PRIMARY KEY,
                        poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
                        label TEXT NOT NULL,
                        position INTEGER NOT NULL DEFAULT 0
                    )
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS mj_poll_votes (
                        poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
                        option_id INTEGER NOT NULL REFERENCES mj_poll_options(id) ON DELETE CASCADE,
                        voter_telegram_id BIGINT NOT NULL,
                        grade SMALLINT NOT NULL CHECK (grade BETWEEN 1 AND 5),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (poll_id, option_id, voter_telegram_id)
                    )
                """)
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_mj_poll_options_poll_pos ON mj_poll_options (poll_id, position)")
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_mj_poll_votes_poll_voter ON mj_poll_votes (poll_id, voter_telegram_id)")
                await cur.execute("ALTER TABLE mj_polls ADD COLUMN IF NOT EXISTS poll_type VARCHAR(16) NOT NULL DEFAULT 'mj'")
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS mj_poll_rankings (
                        poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
                        option_id INTEGER NOT NULL REFERENCES mj_poll_options(id) ON DELETE CASCADE,
                        voter_telegram_id BIGINT NOT NULL,
                        rank_pos SMALLINT NOT NULL CHECK (rank_pos >= 1),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (poll_id, option_id, voter_telegram_id)
                    )
                """)
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_mj_poll_rankings_poll_voter ON mj_poll_rankings (poll_id, voter_telegram_id)")
                await cur.execute("ALTER TABLE mj_polls ADD COLUMN IF NOT EXISTS avail_scope VARCHAR(16) NOT NULL DEFAULT 'weekend'")
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS user_availability_tz (
                        user_telegram_id BIGINT PRIMARY KEY,
                        utc_offset_hours SMALLINT NOT NULL CHECK (utc_offset_hours BETWEEN -12 AND 14),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS avail_poll_responses (
                        poll_id INTEGER NOT NULL REFERENCES mj_polls(id) ON DELETE CASCADE,
                        voter_telegram_id BIGINT NOT NULL,
                        utc_offset_hours SMALLINT NOT NULL CHECK (utc_offset_hours BETWEEN -12 AND 14),
                        sat_mask INTEGER NOT NULL DEFAULT 0,
                        sun_mask INTEGER NOT NULL DEFAULT 0,
                        wd_mask INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (poll_id, voter_telegram_id)
                    )
                """)
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_avail_poll_responses_poll ON avail_poll_responses (poll_id)")

                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS scheduled_broadcasts (
                        id SERIAL PRIMARY KEY,
                        activity_id INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
                        source_chat_id BIGINT NOT NULL,
                        source_message_id BIGINT NOT NULL,
                        admin_chat_id BIGINT NOT NULL,
                        scheduled_at TIMESTAMPTZ NOT NULL,
                        status VARCHAR(20) NOT NULL DEFAULT 'pending',
                        created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await cur.execute("ALTER TABLE scheduled_broadcasts ADD COLUMN IF NOT EXISTS target_activity_ids TEXT DEFAULT NULL")
                await cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS fulfilled_at TIMESTAMPTZ DEFAULT NULL")
                await cur.execute("ALTER TABLE activities ADD COLUMN IF NOT EXISTS photo_id TEXT DEFAULT NULL")
                await cur.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS photo_id TEXT DEFAULT NULL")
                await cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_transactions_purchase_unfulfilled
                    ON transactions (from_user_id, to_user_id, created_at DESC)
                    WHERE type = 'purchase' AND fulfilled_at IS NULL
                """)
                await cur.execute("""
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
                    )
                """)
                await cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS offer_id INTEGER DEFAULT NULL")
                await cur.execute("ALTER TABLE deal_reviews ADD COLUMN IF NOT EXISTS offer_id INTEGER DEFAULT NULL")
                await cur.execute("ALTER TABLE deal_reviews ADD COLUMN IF NOT EXISTS offer_chat_id BIGINT DEFAULT NULL")
                await cur.execute("ALTER TABLE deal_reviews ADD COLUMN IF NOT EXISTS offer_message_id BIGINT DEFAULT NULL")
                await cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_deal_reviews_seller_created
                    ON deal_reviews (seller_id, created_at DESC)
                """)
                await cur.execute("""
                    CREATE INDEX IF NOT EXISTS idx_deal_reviews_offer_id
                    ON deal_reviews (offer_id)
                    WHERE offer_id IS NOT NULL
                """)

                # Безопасность Supabase: включаем RLS на всех таблицах public (в т.ч. созданных выше)
                # и отзываем публичные права PostgREST (anon / authenticated), не затрагивая роль бота (postgres).
                await cur.execute("""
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
                            EXCEPTION WHEN insufficient_privilege THEN NULL;
                            END;
                        END IF;
                        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                            EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM authenticated;';
                            EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;';
                            EXECUTE 'REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM authenticated;';
                            BEGIN
                                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM authenticated;';
                                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM authenticated;';
                            EXCEPTION WHEN insufficient_privilege THEN NULL;
                            END;
                        END IF;
                    END $$;
                """)

                # FIN-NEW-04: Разрешаем 2 проводки welcome_bonus (из Фонда id=0 и Казны id=treasury_id) при stepwise-начислении
                await cur.execute("DROP INDEX IF EXISTS uq_transactions_welcome_bonus")
                await cur.execute("""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_transactions_welcome_bonus
                    ON transactions (to_user_id, from_user_id)
                    WHERE type = 'welcome_bonus'
                """)

                # Синхронизация sequences (Гарантируем, что значение sequence >= 1)
                await cur.execute("SELECT setval('users_id_seq', GREATEST(COALESCE((SELECT MAX(id) FROM users), 1), 1))")
                await cur.execute("SELECT setval('activities_id_seq', GREATEST(COALESCE((SELECT MAX(id) FROM activities), 1), 1))")

                default_settings = {
                    'demurrage_rate': '1.0', 'demurrage_enabled': '0', 'exchange_rate': '1.0',
                    'welcome_message_bot': LEXICON_RU["default_welcome_bot"],
                    'welcome_message_group': LEXICON_RU["default_welcome_group"],
                    'welcome_bonus_amount': '1500',
                    'welcome_bonus_message': LEXICON_RU["default_welcome_bonus"],
                    'default_reminder_text': LEXICON_RU["default_reminder"],
                    'default_start_reminder_text': LEXICON_RU["default_start_reminder"],
                    'events_digest_template': LEXICON_RU["default_events_digest_template"],
                    'activities_description': '<b>🎨 Активности сообщества</b>',
                    'closed_club_enabled': '1',
                    'prepayment_enabled': '0',
                    'demurrage_interval_days': '1',
                    'demurrage_last_run': '1970-01-01',
                    'welcome_group_enabled': '1',
                    'welcome_group_delete_minutes': '0',
                    'tag_reward_delete_minutes': '1',
                    'welcome_thread_id': '0',
                    'bonus_source_mode': 'stepwise',
                    'events_digest_thread_id': '0',
                    'events_digest_enabled': '0',
                    'events_digest_weekday': '0',
                    'events_digest_hour': '9',
                    'events_digest_minute': '0',
                    'events_digest_last_pinned_msg_id': '',
                    'events_digest_last_sent_date': '',
                    'main_menu_photo_id': ''
                }

                for key, value in default_settings.items():
                    await cur.execute(
                        "INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                        (key, value)
                    )
                await cur.execute(
                    "UPDATE settings SET value = %s WHERE key = 'activities_description' AND value = %s",
                    ('<b>🎨 Активности сообщества</b>', '<b>🎨 Активности сообщества</b>\n\nВыберите направление:')
                )
                await cur.execute(
                    "UPDATE settings SET value = %s WHERE key = 'welcome_bonus_message' AND value LIKE %s",
                    (LEXICON_RU["default_welcome_bonus"], '%условная единица учета%')
                )

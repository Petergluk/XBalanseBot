# app/db/tags.py
import logging
from typing import Any, Dict, List, Optional
from decimal import Decimal
from psycopg.rows import dict_row
from app.config import SYSTEM_FUND_USER_ID
from app.db.base import BaseRepository

logger = logging.getLogger(__name__)


class TagRewardRepository(BaseRepository):
    """Репозиторий для работы с правилами хэштегов и логами наград."""

    async def get_all_tag_rules(self) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM tag_rules ORDER BY id")
                return await cur.fetchall()

    async def get_active_tag_rules(self) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM tag_rules WHERE is_active = TRUE ORDER BY id")
                return await cur.fetchall()

    async def get_tag_rule(self, rule_id: int) -> Optional[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM tag_rules WHERE id = %s", (rule_id,))
                return await cur.fetchone()

    async def create_tag_rule(self, hashtag: str, min_chars: int, reward, limit_amount: int, limit_period_days: int,
                              thread_id: Optional[int], group_msg: Optional[str], bot_msg: Optional[str],
                              reaction: str) -> int:
        clean_tag = hashtag.lstrip('#').lower()
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT id FROM tag_rules WHERE LOWER(hashtag) = %s ORDER BY id LIMIT 1",
                    (clean_tag,)
                )
                existing = await cur.fetchone()
                if existing:
                    rule_id = existing[0]
                    await cur.execute(
                        """UPDATE tag_rules
                           SET hashtag = %s, min_chars = %s, reward = %s, limit_amount = %s,
                               limit_period_days = %s, thread_id = %s, group_msg = %s,
                               bot_msg = %s, reaction = %s, is_active = TRUE
                           WHERE id = %s""",
                        (clean_tag, min_chars, reward, limit_amount, limit_period_days, thread_id, group_msg, bot_msg, reaction, rule_id)
                    )
                    return rule_id
                await cur.execute(
                    """INSERT INTO tag_rules (hashtag, min_chars, reward, limit_amount, limit_period_days, thread_id, group_msg, bot_msg, reaction)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (clean_tag, min_chars, reward, limit_amount, limit_period_days, thread_id, group_msg, bot_msg, reaction)
                )
                row = await cur.fetchone()
                return row[0] if row else 0

    async def update_tag_rule_fields(self, rule_id: int, **fields) -> bool:
        allowed = {
            "hashtag", "min_chars", "reward", "limit_amount",
            "limit_period_days", "thread_id", "group_msg", "bot_msg",
            "reaction", "is_active"
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        set_clause = ", ".join(f"{k} = %s" for k in updates.keys())
        params = list(updates.values()) + [rule_id]
        async with self.pool.connection() as conn:
            await conn.execute(f"UPDATE tag_rules SET {set_clause} WHERE id = %s", tuple(params))
        return True

    async def delete_tag_rule(self, rule_id: int):
        async with self.pool.connection() as conn:
            await conn.execute("DELETE FROM tag_rules WHERE id = %s", (rule_id,))

    async def get_rewarded_message(self, message_id: int) -> Optional[Dict[str, Any]]:
        """Проверяет, было ли уже начислено за это сообщение."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM tag_rewards_log WHERE message_id = %s", (message_id,))
                return await cur.fetchone()

    async def log_tag_reward(self, user_telegram_id: int, message_id: int, rule_id: int):
        async with self.pool.connection() as conn:
            await conn.execute(
                """INSERT INTO tag_rewards_log (user_telegram_id, message_id, rule_id)
                   VALUES (%s, %s, %s) ON CONFLICT (message_id) DO NOTHING""",
                (user_telegram_id, message_id, rule_id)
            )

    async def count_today_tag_rewards(self, user_telegram_id: int, rule_id: int) -> int:
        """Считает количество начислений за сегодня для данного пользователя и правила."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """SELECT COUNT(*) FROM tag_rewards_log
                       WHERE user_telegram_id = %s AND rule_id = %s
                         AND rewarded_at >= CURRENT_DATE""",
                    (user_telegram_id, rule_id)
                )
                row = await cur.fetchone()
                return row[0] if row else 0

    async def award_tag_reward(self, telegram_id: int, reward, comment: str):
        """Начисляет орфы пользователю за хэштег-пост с учётом выбранного источника бонусов."""
        reward = Decimal(str(reward))
        user = await self.get_user(telegram_id=telegram_id)
        if not user:
            return
        bonus_mode = await self.get_setting('bonus_source_mode', 'stepwise') if hasattr(self, 'get_setting') else 'stepwise'
        async with self.pool.connection() as conn:
            async with conn.transaction():
                await self._allocate_bonus_from_source(
                    conn,
                    recipient_user_id=user['id'],
                    amount=reward,
                    tx_type='tag_reward',
                    comment=comment,
                    bonus_mode=bonus_mode,
                )

    async def award_tag_reward_once(
        self,
        user_telegram_id: int,
        message_id: int,
        rule_id: int,
        reward,
        comment: str,
        limit_amount: int = 0,
        limit_period_days: int = 1
    ) -> bool:
        """
        Атомарно логирует сообщение и начисляет награду только один раз
        с учётом 3-позиционного переключателя источника бонусов (bonus_source_mode).
        """
        reward = Decimal(str(reward))
        user = await self.get_user(telegram_id=user_telegram_id)
        if not user:
            return False

        bonus_mode = await self.get_setting('bonus_source_mode', 'stepwise') if hasattr(self, 'get_setting') else 'stepwise'

        async with self.pool.connection() as conn:
            async with conn.transaction():
                await conn.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user['id'],))

                if limit_amount > 0:
                    query_params = [user_telegram_id, rule_id]
                    if limit_period_days == 0:
                        date_filter = ""
                    else:
                        date_filter = "AND rewarded_at >= (CURRENT_DATE - %s::interval)"
                        query_params.append(f"{limit_period_days - 1} days")

                    query = f"""SELECT COUNT(*) FROM tag_rewards_log
                                WHERE user_telegram_id = %s AND rule_id = %s
                                {date_filter}"""
                    cur = await conn.execute(query, tuple(query_params))
                    row = await cur.fetchone()
                    if row and row[0] >= limit_amount:
                        return False

                log_cursor = await conn.execute(
                    """
                    INSERT INTO tag_rewards_log (user_telegram_id, message_id, rule_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (message_id) DO NOTHING
                    RETURNING id
                    """,
                    (user_telegram_id, message_id, rule_id),
                )
                log_row = await log_cursor.fetchone()
                if not log_row:
                    return False

                credited = await self._allocate_bonus_from_source(
                    conn,
                    recipient_user_id=user['id'],
                    amount=reward,
                    tx_type='tag_reward',
                    comment=comment,
                    bonus_mode=bonus_mode,
                )
                if credited <= 0:
                    # Если в режиме 'fund' недостаточно средств в Общем фонде, откатываем лог
                    await conn.execute("DELETE FROM tag_rewards_log WHERE id = %s", (log_row[0],))
                    return False

                return True

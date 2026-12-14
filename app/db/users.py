# app/db/users.py
import logging
from typing import Any, Dict, List, Optional
from psycopg.rows import dict_row
from app.db.base import BaseRepository

logger = logging.getLogger(__name__)

class UserRepository(BaseRepository):
    """Репозиторий для работы с пользователями."""

    async def get_user(self, telegram_id: int = None, username: str = None) -> Optional[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                if telegram_id is not None:
                    await cur.execute("SELECT * FROM users WHERE telegram_id = %s", (telegram_id,))
                elif username:
                    await cur.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(%s) ORDER BY id DESC LIMIT 1", (username.lstrip('@'),))
                else:
                    return None
                return await cur.fetchone()

    async def create_user(self, telegram_id: int, username: Optional[str], is_admin: bool = False):
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "INSERT INTO users (telegram_id, username, is_admin) VALUES (%s, %s, %s) RETURNING id",
                    (telegram_id, username.lower() if username else None, is_admin)
                )
                new_user_id_row = await cur.fetchone()
                if new_user_id_row:
                    await cur.execute(
                        "INSERT INTO user_subscriptions (user_id, activity_id) VALUES (%s, 1) ON CONFLICT DO NOTHING",
                        (new_user_id_row[0],)
                    )

    async def update_user_username(self, telegram_id: int, username: str):
        clean_user = username.lower().lstrip('@')
        async with self.pool.connection() as conn:
            async with conn.transaction():
                # Очищаем устаревший username у других записей при смене ника пользователем:
                await conn.execute(
                    "UPDATE users SET username = NULL WHERE LOWER(username) = LOWER(%s) AND telegram_id != %s",
                    (clean_user, telegram_id)
                )
                await conn.execute("UPDATE users SET username = %s WHERE telegram_id = %s", (clean_user, telegram_id))

    async def set_user_custom_reminder(self, telegram_id: int, minutes: Optional[int]) -> None:
        """Устанавливает персональное время предварительного напоминания (None = по умолчанию из события, 0 = выкл, >0 = за N минут)."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE users SET custom_reminder_minutes = %s WHERE telegram_id = %s",
                (minutes, telegram_id)
            )

    async def get_distinct_custom_reminder_offsets(self) -> List[int]:
        """Возвращает список всех уникальных пользовательских значений custom_reminder_minutes > 0."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT DISTINCT custom_reminder_minutes FROM users "
                    "WHERE custom_reminder_minutes IS NOT NULL AND custom_reminder_minutes > 0"
                )
                rows = await cur.fetchall()
                return sorted([int(r[0]) for r in rows if r and r[0] is not None and int(r[0]) > 0])

    async def set_admin_status(self, telegram_id: int, is_admin: bool):
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE users SET is_admin = %s WHERE telegram_id = %s", (is_admin, telegram_id))

    async def get_all_admins(self) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM users WHERE is_admin = TRUE")
                return await cur.fetchall()

    async def handle_debt_repayment(self, user_id: int):
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT balance, grace_credit_used FROM users WHERE id = %s", (user_id,))
                user = await cur.fetchone()
                if user and user['grace_credit_used'] and user['balance'] >= 0:
                    await conn.execute("UPDATE users SET grace_credit_used = FALSE WHERE id = %s", (user_id,))
                    logger.info(f"Grace credit flag reset for user_id {user_id} due to positive balance.")

    async def get_returning_user_stats(self, telegram_id: int) -> Optional[dict]:
        """Получает статистику (переведено, получено, списано) для вернувшегося пользователя"""
        user = await self.get_user(telegram_id=telegram_id)
        if not user:
            return None
        
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                # Отправлено (людям)
                await cur.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE from_user_id = %s AND to_user_id IS NOT NULL", (user['id'],))
                sent = (await cur.fetchone())[0]
                
                # Получено (от людей)
                await cur.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE to_user_id = %s AND from_user_id IS NOT NULL", (user['id'],))
                received = (await cur.fetchone())[0]
                
                # Списано системой (демерредж, оплата событий)
                await cur.execute(
                    "SELECT COALESCE(SUM(amount), 0) FROM transactions "
                    "WHERE from_user_id = %s AND (to_user_id IS NULL OR to_user_id = 0)",
                    (user['id'],)
                )
                deducted = (await cur.fetchone())[0]
                
        return {
            'balance': user['balance'],
            'sent': sent,
            'received': received,
            'deducted': deducted
        }

    async def get_users_by_ids(self, user_ids: list) -> list:
        """Возвращает полные данные пользователей по списку ID."""
        if not user_ids:
            return []
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM users WHERE id = ANY(%s::int[])", (list(user_ids),))
                return await cur.fetchall()

    async def get_all_users(self) -> List[Dict[str, Any]]:
        """Возвращает всех пользователей (без фонда). ОСТОРОЖНО: может загрузить память."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM users WHERE telegram_id != 0 ORDER BY id")
                return await cur.fetchall()
                
    async def get_total_users_count(self) -> int:
        """Возвращает общее количество пользователей (исключая фонд)."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT COUNT(*) FROM users WHERE telegram_id != 0")
                return (await cur.fetchone())[0]
                
    async def get_users_page(self, limit: int, offset: int) -> List[Dict[str, Any]]:
        """Возвращает список пользователей с лимитом и смещением."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT * FROM users WHERE telegram_id != 0 ORDER BY id LIMIT %s OFFSET %s", (limit, offset))
                return await cur.fetchall()

    async def create_user_invite(self, inviter_user_id: int, token: str, max_uses: int = 1) -> str:
        """Создает инвайт-токен (одноразовый для участников или на max_uses активаций для админа)."""
        safe_max = max(1, int(max_uses or 1))
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO user_invites (token, inviter_user_id, max_uses, uses_count) VALUES (%s, %s, %s, 0)",
                (token, inviter_user_id, safe_max)
            )
        return token

    async def get_invite_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        """Возвращает запись инвайта вместе с данными пригласившего участника."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT ui.*, u.username AS inviter_username, u.telegram_id AS inviter_telegram_id
                    FROM user_invites ui
                    JOIN users u ON ui.inviter_user_id = u.id
                    WHERE ui.token = %s
                    """,
                    (token,)
                )
                return await cur.fetchone()

    async def has_user_claimed_any_invite(self, telegram_id: int) -> bool:
        """Проверяет, активировал ли данный telegram_id хотя бы один инвайт ранее."""
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                """
                SELECT 1 FROM user_invite_claims WHERE claimed_by_telegram_id = %s
                UNION
                SELECT 1 FROM user_invites WHERE claimed_by_telegram_id = %s
                LIMIT 1
                """,
                (telegram_id, telegram_id)
            )
            return bool(await cur.fetchone())

    async def claim_user_invite(self, token: str, telegram_id: int) -> Optional[Dict[str, Any]]:
        """
        Атомарно закрепляет одноразовый или многоразовый (до max_uses) инвайт за telegram_id.
        Если лимит активаций исчерпан другими людьми — возвращает None.
        """
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        "SELECT * FROM user_invites WHERE token = %s FOR UPDATE",
                        (token,)
                    )
                    inv = await cur.fetchone()
                    if not inv:
                        return None

                    invite_id = inv["id"]
                    await cur.execute(
                        "SELECT * FROM user_invite_claims WHERE invite_id = %s AND claimed_by_telegram_id = %s",
                        (invite_id, telegram_id)
                    )
                    existing_claim = await cur.fetchone()
                    if existing_claim or inv.get("claimed_by_telegram_id") == telegram_id:
                        return inv

                    max_uses = int(inv.get("max_uses") or 1)
                    uses_count = int(inv.get("uses_count") or 0)
                    # Учитываем старые одноразовые записи, где uses_count=0, но claimed_by_telegram_id уже заполнен
                    if uses_count == 0 and inv.get("claimed_by_telegram_id") is not None:
                        uses_count = 1

                    if uses_count >= max_uses:
                        return None

                    await cur.execute(
                        """
                        INSERT INTO user_invite_claims (invite_id, claimed_by_telegram_id)
                        VALUES (%s, %s)
                        ON CONFLICT (invite_id, claimed_by_telegram_id) DO NOTHING
                        """,
                        (invite_id, telegram_id)
                    )
                    await cur.execute(
                        """
                        UPDATE user_invites
                        SET uses_count = %s,
                            claimed_by_telegram_id = COALESCE(claimed_by_telegram_id, %s)
                        WHERE id = %s
                        RETURNING *
                        """,
                        (uses_count + 1, telegram_id, invite_id)
                    )
                    return await cur.fetchone()

    async def finalize_user_invite(self, telegram_id: int, new_user_id: int) -> Optional[int]:
        """При завершении регистрации связывает нового участника с его пригласителем."""
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        UPDATE user_invite_claims
                        SET used_by_user_id = %s, used_at = NOW()
                        WHERE claimed_by_telegram_id = %s AND used_by_user_id IS NULL
                        RETURNING invite_id
                        """,
                        (new_user_id, telegram_id)
                    )
                    claim_row = await cur.fetchone()
                    inviter_id = None
                    if claim_row:
                        await cur.execute(
                            """
                            UPDATE user_invites
                            SET used_by_user_id = COALESCE(used_by_user_id, %s),
                                used_at = COALESCE(used_at, NOW())
                            WHERE id = %s
                            RETURNING inviter_user_id
                            """,
                            (new_user_id, claim_row["invite_id"])
                        )
                        inv_row = await cur.fetchone()
                        if inv_row:
                            inviter_id = inv_row.get("inviter_user_id")
                    else:
                        await cur.execute(
                            """
                            UPDATE user_invites
                            SET used_by_user_id = %s, used_at = NOW()
                            WHERE claimed_by_telegram_id = %s AND used_by_user_id IS NULL
                            RETURNING inviter_user_id
                            """,
                            (new_user_id, telegram_id)
                        )
                        inv_row = await cur.fetchone()
                        if inv_row:
                            inviter_id = inv_row.get("inviter_user_id")

                    if inviter_id and inviter_id != new_user_id:
                        await conn.execute(
                            "UPDATE users SET invited_by_user_id = %s WHERE id = %s AND invited_by_user_id IS NULL",
                            (inviter_id, new_user_id)
                        )
                    return inviter_id

    async def get_user_invite_tree(self, user_id: int) -> Dict[str, Any]:
        """Возвращает информацию о том, кто пригласил пользователя и кого пригласил он."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT inv.id, inv.username, inv.telegram_id
                    FROM users u
                    LEFT JOIN users inv ON u.invited_by_user_id = inv.id
                    WHERE u.id = %s
                    """,
                    (user_id,)
                )
                inviter = await cur.fetchone()
                if not inviter or inviter.get("id") is None:
                    inviter = None

                await cur.execute(
                    """
                    SELECT id, username, telegram_id
                    FROM users
                    WHERE invited_by_user_id = %s
                    ORDER BY id ASC
                    """,
                    (user_id,)
                )
                invitees = await cur.fetchall()

        return {"inviter": inviter, "invitees": invitees}

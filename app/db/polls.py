# app/db/polls.py
"""Независимый репозиторий для голосований по методу Majority Judgment."""
import logging
from typing import Any, Dict, List, Optional, Sequence
from psycopg.rows import dict_row
from app.db.base import BaseRepository

logger = logging.getLogger(__name__)
_UNSET = object()


class PollRepository(BaseRepository):
    """CRUD и голоса для таблиц mj_polls, mj_poll_options, mj_poll_votes."""

    async def create_mj_poll(
        self,
        creator_user_id: int,
        title: str,
        options: Sequence[str],
        description: Optional[str] = None,
        is_anonymous: bool = True,
        poll_type: str = "mj",
        avail_scope: str = "weekend",
    ) -> int:
        clean_title = (title or "").strip()
        clean_desc = (description or "").strip() or None
        clean_options = [o.strip() for o in options if o and o.strip()]
        clean_type = poll_type if poll_type in ("schulze", "availability") else "mj"
        clean_scope = avail_scope if avail_scope in ("weekend", "weekday", "both") else "weekend"
        if not clean_title:
            raise ValueError("empty_title")
        if clean_type != "availability" and len(clean_options) < 2:
            raise ValueError("not_enough_options")

        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO mj_polls (creator_id, title, description, is_anonymous, status, poll_type, avail_scope)
                        VALUES (%s, %s, %s, %s, 'active', %s, %s)
                        RETURNING id
                        """,
                        (creator_user_id, clean_title, clean_desc, bool(is_anonymous), clean_type, clean_scope),
                    )
                    poll_id = (await cur.fetchone())[0]
                    for pos, label in enumerate(clean_options):
                        await cur.execute(
                            """
                            INSERT INTO mj_poll_options (poll_id, label, position)
                            VALUES (%s, %s, %s)
                            """,
                            (poll_id, label, pos),
                        )
                    return int(poll_id)

    async def get_mj_poll(self, poll_id: int) -> Optional[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT p.*, u.telegram_id AS creator_telegram_id, u.username AS creator_username
                    FROM mj_polls p
                    JOIN users u ON u.id = p.creator_id
                    WHERE p.id = %s
                    """,
                    (poll_id,),
                )
                return await cur.fetchone()

    async def get_mj_poll_options(self, poll_id: int) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT id, poll_id, label, position
                    FROM mj_poll_options
                    WHERE poll_id = %s
                    ORDER BY position ASC, id ASC
                    """,
                    (poll_id,),
                )
                return await cur.fetchall()

    async def list_mj_polls(self, limit: int = 20) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        p.*,
                        u.telegram_id AS creator_telegram_id,
                        u.username AS creator_username,
                        (
                            CASE
                                WHEN p.poll_type = 'availability'
                                    THEN (SELECT COUNT(*) FROM avail_poll_responses a WHERE a.poll_id = p.id)
                                WHEN p.poll_type = 'schulze'
                                    THEN (SELECT COUNT(DISTINCT r.voter_telegram_id) FROM mj_poll_rankings r WHERE r.poll_id = p.id)
                                ELSE (SELECT COUNT(DISTINCT v.voter_telegram_id) FROM mj_poll_votes v WHERE v.poll_id = p.id)
                            END
                        ) AS voters_count,
                        (SELECT COUNT(*) FROM mj_poll_options o WHERE o.poll_id = p.id) AS options_count
                    FROM mj_polls p
                    JOIN users u ON u.id = p.creator_id
                    ORDER BY
                        CASE WHEN p.status = 'active' THEN 0 ELSE 1 END,
                        p.created_at DESC,
                        p.id DESC
                    LIMIT %s
                    """,
                    (int(limit),),
                )
                return await cur.fetchall()

    async def upsert_mj_vote(
        self,
        poll_id: int,
        option_id: int,
        voter_telegram_id: int,
        grade: int,
    ) -> bool:
        """Сохраняет или обновляет оценку пользователя (1..5), только если опрос активен."""
        if not (1 <= int(grade) <= 5):
            raise ValueError("invalid_grade")

        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO mj_poll_votes (poll_id, option_id, voter_telegram_id, grade, updated_at)
                    SELECT p.id, o.id, %s, %s, NOW()
                    FROM mj_polls p
                    JOIN mj_poll_options o ON o.poll_id = p.id
                    WHERE p.id = %s AND o.id = %s AND p.status = 'active'
                    ON CONFLICT (poll_id, option_id, voter_telegram_id)
                    DO UPDATE SET grade = EXCLUDED.grade, updated_at = NOW()
                    """,
                    (int(voter_telegram_id), int(grade), int(poll_id), int(option_id)),
                )
                return cur.rowcount > 0

    async def get_mj_user_votes(self, poll_id: int, voter_telegram_id: int) -> Dict[int, int]:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT option_id, grade
                    FROM mj_poll_votes
                    WHERE poll_id = %s AND voter_telegram_id = %s
                    """,
                    (int(poll_id), int(voter_telegram_id)),
                )
                rows = await cur.fetchall()
                return {int(opt_id): int(grade) for opt_id, grade in rows}

    async def get_mj_votes_grouped(self, poll_id: int) -> Dict[str, Any]:
        """Возвращает {votes_by_option: {opt_id: [grade, ...]}, total_voters: int}."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT option_id, grade, voter_telegram_id
                    FROM mj_poll_votes
                    WHERE poll_id = %s
                    """,
                    (int(poll_id),),
                )
                rows = await cur.fetchall()
        votes_by_option: Dict[int, List[int]] = {}
        voters = set()
        for opt_id, grade, voter_tg_id in rows:
            votes_by_option.setdefault(int(opt_id), []).append(int(grade))
            voters.add(int(voter_tg_id))
        return {"votes_by_option": votes_by_option, "total_voters": len(voters)}

    async def get_mj_voters_count(self, poll_id: int) -> int:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT CASE
                        WHEN poll_type = 'availability'
                            THEN (SELECT COUNT(*) FROM avail_poll_responses WHERE poll_id = %s)
                        WHEN poll_type = 'schulze'
                            THEN (SELECT COUNT(DISTINCT voter_telegram_id) FROM mj_poll_rankings WHERE poll_id = %s)
                        ELSE (SELECT COUNT(DISTINCT voter_telegram_id) FROM mj_poll_votes WHERE poll_id = %s)
                    END
                    FROM mj_polls WHERE id = %s
                    """,
                    (int(poll_id), int(poll_id), int(poll_id), int(poll_id)),
                )
                row = await cur.fetchone()
                return int(row[0] or 0) if row else 0

    async def save_mj_ranking(
        self,
        poll_id: int,
        voter_telegram_id: int,
        ordered_option_ids: Sequence[int],
    ) -> bool:
        """Атомарно сохраняет упорядоченный выбор пользователя для опроса Шульца."""
        unique_ids: List[int] = []
        seen = set()
        for oid in ordered_option_ids:
            iv = int(oid)
            if iv not in seen:
                seen.add(iv)
                unique_ids.append(iv)
        if not unique_ids:
            return False

        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT id FROM mj_polls WHERE id = %s AND status = 'active' AND poll_type = 'schulze' FOR SHARE",
                        (int(poll_id),),
                    )
                    if not await cur.fetchone():
                        return False
                    await cur.execute(
                        "SELECT id FROM mj_poll_options WHERE poll_id = %s",
                        (int(poll_id),),
                    )
                    valid_ids = {int(r[0]) for r in await cur.fetchall()}
                    filtered = [oid for oid in unique_ids if oid in valid_ids]
                    if not filtered:
                        return False
                    await cur.execute(
                        "DELETE FROM mj_poll_rankings WHERE poll_id = %s AND voter_telegram_id = %s",
                        (int(poll_id), int(voter_telegram_id)),
                    )
                    for pos, oid in enumerate(filtered, start=1):
                        await cur.execute(
                            """
                            INSERT INTO mj_poll_rankings (poll_id, option_id, voter_telegram_id, rank_pos, updated_at)
                            VALUES (%s, %s, %s, %s, NOW())
                            """,
                            (int(poll_id), oid, int(voter_telegram_id), pos),
                        )
                    return True

    async def get_mj_user_ranking(self, poll_id: int, voter_telegram_id: int) -> List[int]:
        """Возвращает упорядоченный список option_id, выбранный пользователем."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT option_id
                    FROM mj_poll_rankings
                    WHERE poll_id = %s AND voter_telegram_id = %s
                    ORDER BY rank_pos ASC, option_id ASC
                    """,
                    (int(poll_id), int(voter_telegram_id)),
                )
                rows = await cur.fetchall()
                return [int(r[0]) for r in rows]

    async def get_mj_schulze_ballots(self, poll_id: int) -> List[Dict[int, int]]:
        """Возвращает список бюллетеней [{option_id: rank_pos}, ...] для метода Шульца."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT voter_telegram_id, option_id, rank_pos
                    FROM mj_poll_rankings
                    WHERE poll_id = %s
                    ORDER BY voter_telegram_id ASC, rank_pos ASC
                    """,
                    (int(poll_id),),
                )
                rows = await cur.fetchall()
        by_voter: Dict[int, Dict[int, int]] = {}
        for uid, oid, rank_pos in rows:
            by_voter.setdefault(int(uid), {})[int(oid)] = int(rank_pos)
        return list(by_voter.values())

    async def get_mj_open_schulze_ballots(self, poll_id: int) -> List[Dict[str, Any]]:
        """Для открытых опросов Шульца возвращает ранги по участникам."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        r.voter_telegram_id,
                        u.username,
                        r.option_id,
                        r.rank_pos
                    FROM mj_poll_rankings r
                    LEFT JOIN users u ON u.telegram_id = r.voter_telegram_id
                    WHERE r.poll_id = %s
                    ORDER BY r.voter_telegram_id ASC, r.rank_pos ASC
                    """,
                    (int(poll_id),),
                )
                return await cur.fetchall()

    async def get_mj_open_ballots(self, poll_id: int) -> List[Dict[str, Any]]:
        """Для открытых (неанонимных) опросов возвращает оценки по участникам."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT
                        v.voter_telegram_id,
                        u.username,
                        v.option_id,
                        v.grade
                    FROM mj_poll_votes v
                    LEFT JOIN users u ON u.telegram_id = v.voter_telegram_id
                    WHERE v.poll_id = %s
                    ORDER BY v.voter_telegram_id ASC, v.option_id ASC
                    """,
                    (int(poll_id),),
                )
                return await cur.fetchall()

    async def update_mj_poll_message(
        self,
        poll_id: int,
        group_chat_id: int,
        group_message_id: int,
        group_thread_id: Optional[int] = None,
    ) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                UPDATE mj_polls
                SET group_chat_id = %s, group_message_id = %s, group_thread_id = %s
                WHERE id = %s
                """,
                (int(group_chat_id), int(group_message_id), group_thread_id, int(poll_id)),
            )

    async def close_mj_poll(self, poll_id: int) -> bool:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE mj_polls
                    SET status = 'closed', closed_at = NOW()
                    WHERE id = %s AND status = 'active'
                    """,
                    (int(poll_id),),
                )
                return cur.rowcount > 0

    async def update_mj_poll_meta(
        self,
        poll_id: int,
        *,
        title: Any = _UNSET,
        description: Any = _UNSET,
        is_anonymous: Any = _UNSET,
        poll_type: Any = _UNSET,
        avail_scope: Any = _UNSET,
    ) -> bool:
        """Обновляет поля неопубликованного активного опроса."""
        sets: List[str] = []
        params: List[Any] = []
        if title is not _UNSET:
            clean_title = (title or "").strip()
            if not clean_title:
                raise ValueError("empty_title")
            sets.append("title = %s")
            params.append(clean_title)
        if description is not _UNSET:
            clean_desc = (description or "").strip() or None
            sets.append("description = %s")
            params.append(clean_desc)
        if is_anonymous is not _UNSET:
            sets.append("is_anonymous = %s")
            params.append(bool(is_anonymous))
        if poll_type is not _UNSET:
            clean_type = poll_type if poll_type in ("schulze", "availability") else "mj"
            sets.append("poll_type = %s")
            params.append(clean_type)
        if avail_scope is not _UNSET:
            clean_scope = avail_scope if avail_scope in ("weekend", "weekday", "both") else "weekend"
            sets.append("avail_scope = %s")
            params.append(clean_scope)
        if not sets:
            return False
        params.append(int(poll_id))
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    UPDATE mj_polls
                    SET {', '.join(sets)}
                    WHERE id = %s AND status = 'active' AND group_message_id IS NULL
                    """,
                    tuple(params),
                )
                return cur.rowcount > 0

    async def replace_mj_poll_options(self, poll_id: int, options: Sequence[str]) -> bool:
        """Полностью заменяет список вариантов для неопубликованного опроса без голосов."""
        clean_options = [o.strip() for o in options if o and o.strip()]
        if len(clean_options) < 2:
            raise ValueError("not_enough_options")
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        SELECT status, group_message_id,
                               (
                                   (SELECT COUNT(*) FROM mj_poll_votes WHERE poll_id = mj_polls.id)
                                   + (SELECT COUNT(*) FROM mj_poll_rankings WHERE poll_id = mj_polls.id)
                               )
                        FROM mj_polls
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (int(poll_id),),
                    )
                    row = await cur.fetchone()
                    if not row or row[0] != "active" or row[1] is not None or int(row[2] or 0) > 0:
                        return False
                    await cur.execute("DELETE FROM mj_poll_options WHERE poll_id = %s", (int(poll_id),))
                    for pos, label in enumerate(clean_options):
                        await cur.execute(
                            """
                            INSERT INTO mj_poll_options (poll_id, label, position)
                            VALUES (%s, %s, %s)
                            """,
                            (int(poll_id), label, pos),
                        )
                    return True

    # --- Опросы доступного времени (часовые пояса + битовые маски слотов) ---

    async def get_user_availability_tz(self, user_telegram_id: int) -> Optional[int]:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT utc_offset_hours FROM user_availability_tz WHERE user_telegram_id = %s",
                    (int(user_telegram_id),),
                )
                row = await cur.fetchone()
                return int(row[0]) if row is not None else None

    async def save_user_availability_tz(self, user_telegram_id: int, utc_offset_hours: int) -> None:
        oh = int(utc_offset_hours)
        if not (-12 <= oh <= 14):
            raise ValueError("invalid_utc_offset")
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO user_availability_tz (user_telegram_id, utc_offset_hours, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (user_telegram_id)
                DO UPDATE SET utc_offset_hours = EXCLUDED.utc_offset_hours, updated_at = NOW()
                """,
                (int(user_telegram_id), oh),
            )

    async def get_avail_poll_response(self, poll_id: int, voter_telegram_id: int) -> Optional[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT poll_id, voter_telegram_id, utc_offset_hours, sat_mask, sun_mask, wd_mask, updated_at
                    FROM avail_poll_responses
                    WHERE poll_id = %s AND voter_telegram_id = %s
                    """,
                    (int(poll_id), int(voter_telegram_id)),
                )
                return await cur.fetchone()

    async def save_avail_poll_response(
        self,
        poll_id: int,
        voter_telegram_id: int,
        utc_offset_hours: int,
        sat_mask: int,
        sun_mask: int,
        wd_mask: int,
    ) -> bool:
        oh = int(utc_offset_hours)
        if not (-12 <= oh <= 14):
            raise ValueError("invalid_utc_offset")
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO avail_poll_responses
                        (poll_id, voter_telegram_id, utc_offset_hours, sat_mask, sun_mask, wd_mask, updated_at)
                    SELECT p.id, %s, %s, %s, %s, %s, NOW()
                    FROM mj_polls p
                    WHERE p.id = %s AND p.status = 'active' AND p.poll_type = 'availability'
                    ON CONFLICT (poll_id, voter_telegram_id) DO UPDATE
                    SET utc_offset_hours = EXCLUDED.utc_offset_hours,
                        sat_mask = EXCLUDED.sat_mask,
                        sun_mask = EXCLUDED.sun_mask,
                        wd_mask = EXCLUDED.wd_mask,
                        updated_at = NOW()
                    """,
                    (
                        int(voter_telegram_id),
                        oh,
                        int(sat_mask),
                        int(sun_mask),
                        int(wd_mask),
                        int(poll_id),
                    ),
                )
                return cur.rowcount > 0

    async def get_avail_poll_responses(self, poll_id: int) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT voter_telegram_id, utc_offset_hours, sat_mask, sun_mask, wd_mask
                    FROM avail_poll_responses
                    WHERE poll_id = %s
                    """,
                    (int(poll_id),),
                )
                return await cur.fetchall() or []

    async def get_avail_poll_open_responses(self, poll_id: int) -> List[Dict[str, Any]]:
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT r.voter_telegram_id, r.utc_offset_hours, r.sat_mask, r.sun_mask, r.wd_mask, u.username
                    FROM avail_poll_responses r
                    LEFT JOIN users u ON u.telegram_id = r.voter_telegram_id
                    WHERE r.poll_id = %s
                    ORDER BY r.updated_at DESC
                    """,
                    (int(poll_id),),
                )
                return await cur.fetchall() or []

    async def delete_mj_poll(self, poll_id: int) -> bool:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("DELETE FROM mj_polls WHERE id = %s", (int(poll_id),))
                return cur.rowcount > 0

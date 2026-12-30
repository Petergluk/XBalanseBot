# app/db/offers.py
import logging
from typing import Any, Dict, Optional
from psycopg.rows import dict_row
from app.db.base import BaseRepository

logger = logging.getLogger(__name__)

class OfferRepository(BaseRepository):
    """Репозиторий для работы с офферами (маркетплейс)."""

    async def create_offer(
        self,
        seller_telegram_id: int,
        title: str,
        description: Optional[str],
        price,
        photo_id: Optional[str],
        quantity: int = 1,
        duration_days: int = 14,
        offer_type: str = "offer",
        delivery_link: Optional[str] = None
    ) -> int:
        """Создает объявление (предложение или запрос) в БД и возвращает его ID."""
        from decimal import Decimal
        price = Decimal(str(price))
        clean_type = "request" if offer_type == "request" else "offer"
        clean_delivery = (delivery_link or "").strip() or None
        if clean_type == "request":
            clean_delivery = None
        user = await self.get_user(telegram_id=seller_telegram_id)
        if not user:
            raise ValueError("seller_not_found")
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """INSERT INTO offers (seller_id, title, description, price, photo_id, status, quantity, initial_quantity, expires_at, offer_type, delivery_link)
                       VALUES (%s, %s, %s, %s, %s, 'active', %s, %s, CURRENT_TIMESTAMP + %s * interval '1 day', %s, %s) RETURNING id""",
                    (user['id'], title, description, price, photo_id, quantity, quantity, duration_days, clean_type, clean_delivery)
                )
                row = await cur.fetchone()
                return row[0]

    async def get_offer(self, offer_id: int) -> Optional[Dict[str, Any]]:
        """Возвращает объявление по ID, включая информацию о продавце и покупателе."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT o.*, 
                               s.username as seller_username, s.telegram_id as seller_telegram_id,
                               b.username as buyer_username, b.telegram_id as buyer_telegram_id
                        FROM offers o
                        JOIN users s ON o.seller_id = s.id
                        LEFT JOIN users b ON o.buyer_id = b.id
                        WHERE o.id = %s""",
                    (offer_id,)
                )
                return await cur.fetchone()

    async def update_offer_message(self, offer_id: int, chat_id: int, message_id: int):
        """Сохраняет ID сообщения, опубликованного в группе."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE offers SET chat_id = %s, message_id = %s WHERE id = %s",
                (chat_id, message_id, offer_id)
            )

    async def update_offer_fields(self, offer_id: int, **fields) -> Optional[Dict[str, Any]]:
        """Обновляет отдельные поля активного объявления и возвращает обновленную запись."""
        from decimal import Decimal
        set_clauses = []
        params = []
        if "title" in fields:
            set_clauses.append("title = %s")
            params.append(fields["title"])
        if "description" in fields:
            set_clauses.append("description = %s")
            params.append(fields["description"])
        if "price" in fields:
            set_clauses.append("price = %s")
            params.append(Decimal(str(fields["price"])))
        if "quantity" in fields:
            qty_val = int(fields["quantity"])
            set_clauses.append("quantity = %s")
            params.append(qty_val)
            set_clauses.append("initial_quantity = GREATEST(COALESCE(initial_quantity, %s), %s)")
            params.extend([qty_val, qty_val])
        if "duration_days" in fields:
            set_clauses.append("expires_at = CURRENT_TIMESTAMP + %s * interval '1 day'")
            params.append(int(fields["duration_days"]))
        if "delivery_link" in fields:
            set_clauses.append("delivery_link = %s")
            val = (fields["delivery_link"] or "").strip()
            params.append(val or None)
        if not set_clauses:
            return await self.get_offer(offer_id)
        params.append(offer_id)
        async with self.pool.connection() as conn:
            await conn.execute(
                f"UPDATE offers SET {', '.join(set_clauses)} WHERE id = %s AND status = 'active'",
                tuple(params)
            )
        return await self.get_offer(offer_id)

    async def execute_offer_purchase(self, offer_id: int, buyer_telegram_id: int) -> Dict[str, Any]:
        """
        Выполняет транзакцию покупки предложения.
        Проверяет баланс покупателя, осуществляет перевод орфов от покупателя к продавцу,
        записывает транзакцию, уменьшает количество на 1.
        Если количество падает до 0, переводит статус в 'sold'.
        Проверяет, не истек ли срок действия (expires_at).
        Выполняется атомарно с использованием FOR UPDATE с защитой от дедлоков.
        """
        from decimal import Decimal
        from datetime import datetime, timezone
        
        async with self.pool.connection() as conn:
            # Сначала проверяем статус и срок действия без транзакции
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT expires_at, status FROM offers WHERE id = %s", (offer_id,))
                offer_check = await cur.fetchone()
            if not offer_check:
                raise ValueError("offer_not_found")
                
            if offer_check['status'] != 'active':
                raise ValueError(f"offer_already_{offer_check['status']}")
                
            if offer_check['expires_at'] and datetime.now(timezone.utc) > offer_check['expires_at']:
                await conn.execute("UPDATE offers SET status = 'expired' WHERE id = %s", (offer_id,))
                await conn.commit()
                raise ValueError("offer_expired")
                
            async with conn.transaction():
                # 1. Получаем ID покупателя
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (buyer_telegram_id,))
                    buyer_row = await cur.fetchone()
                if not buyer_row:
                    raise ValueError("buyer_not_found")
                buyer_id = buyer_row['id']
                
                # 2. Получаем ID продавца
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT seller_id FROM offers WHERE id = %s", (offer_id,))
                    offer_row = await cur.fetchone()
                if not offer_row:
                    raise ValueError("offer_not_found")
                seller_id = offer_row['seller_id']
                
                if buyer_id == seller_id:
                    raise ValueError("cannot_buy_own_offer")
                
                # 3. Блокируем покупателя и продавца В СТРОГОМ ПОРЯДКЕ ВОЗРАСТАНИЯ ID (защита от дедлока)
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        "SELECT id FROM users WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
                        (buyer_id, seller_id)
                    )
                    await cur.fetchall()
                    
                # 4. Блокируем объявление FOR UPDATE
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM offers WHERE id = %s FOR UPDATE", (offer_id,))
                    offer = await cur.fetchone()
                    
                if offer['status'] != 'active':
                    raise ValueError(f"offer_already_{offer['status']}")
                    
                # Двойная проверка на срок действия под блокировкой
                if offer['expires_at'] and datetime.now(timezone.utc) > offer['expires_at']:
                    await conn.execute("UPDATE offers SET status = 'expired' WHERE id = %s", (offer_id,))
                    raise ValueError("offer_expired")

                # Для лотов со скрытой ссылкой доступа защищаем от случайной повторной оплаты
                if (offer.get('delivery_link') or '').strip():
                    async with conn.cursor(row_factory=dict_row) as cur:
                        await cur.execute(
                            """SELECT id FROM transactions
                               WHERE offer_id = %s AND from_user_id = %s AND type = 'purchase'
                               ORDER BY id DESC LIMIT 1""",
                            (offer_id, buyer_id),
                        )
                        if await cur.fetchone():
                            raise ValueError("already_purchased_offer")

                # 5. Получаем актуальные данные покупателя и продавца
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM users WHERE id = %s", (buyer_id,))
                    buyer = await cur.fetchone()
                    await cur.execute("SELECT * FROM users WHERE id = %s", (seller_id,))
                    seller = await cur.fetchone()

                from app.config import SUPER_ADMIN_ID
                price = Decimal(str(offer['price']))
                if buyer['telegram_id'] != SUPER_ADMIN_ID and buyer['balance'] < price:
                    raise ValueError("insufficient_funds")
                
                # 6. Обновляем балансы
                await conn.execute("UPDATE users SET balance = balance - %s WHERE id = %s", (price, buyer['id']))
                await conn.execute(
                    """UPDATE users
                       SET balance = balance + %s,
                           grace_credit_used = CASE WHEN balance + %s >= 0 THEN FALSE ELSE grace_credit_used END
                       WHERE id = %s""",
                    (price, price, seller['id'])
                )
                
                # 7. Записываем транзакцию (сохраняем offer_id без каскадного удаления)
                comment = f"Покупка товара: {offer['title']}"
                tx_cur = await conn.execute(
                    "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment, offer_id) VALUES (%s, %s, %s, 'purchase', %s, %s) RETURNING id",
                    (buyer['id'], seller['id'], price, comment, offer_id)
                )
                tx_row = await tx_cur.fetchone()
                tx_id = tx_row[0] if tx_row else None
                
                # 8. Увеличиваем счетчик транзакций
                await conn.execute("UPDATE users SET transaction_count = transaction_count + 1 WHERE id IN (%s, %s)", (buyer['id'], seller['id']))
                
                # 9. Уменьшаем количество и сохраняем исходное количество
                new_quantity = max(0, int(offer['quantity']) - 1)
                init_quantity = int(offer['initial_quantity']) if offer.get('initial_quantity') is not None else int(offer['quantity'])
                new_status = 'sold' if new_quantity <= 0 else 'active'
                
                await conn.execute(
                    "UPDATE offers SET quantity = %s, initial_quantity = %s, status = %s, buyer_id = %s WHERE id = %s",
                    (new_quantity, init_quantity, new_status, buyer['id'], offer_id)
                )
                
                # Получаем обновленное объявление
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM offers WHERE id = %s", (offer_id,))
                    updated_offer = await cur.fetchone()
                
                return {
                    "offer": updated_offer,
                    "seller": seller,
                    "buyer": buyer,
                    "price": price,
                    "remaining_quantity": new_quantity,
                    "transaction_id": tx_id,
                }

    async def execute_request_fulfillment(
        self,
        offer_id: int,
        author_telegram_id: int,
        responder_telegram_id: int
    ) -> Dict[str, Any]:
        """
        Подтверждает выбранного исполнителя по запросу (offer_type='request').
        Если у запроса указан бюджет > 0, атомарно переводит орфы от автора запроса исполнителю.
        Уменьшает quantity на 1 и при 0 переводит статус в 'sold'.
        """
        from decimal import Decimal
        from datetime import datetime, timezone

        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT expires_at, status, offer_type FROM offers WHERE id = %s", (offer_id,))
                offer_check = await cur.fetchone()
            if not offer_check:
                raise ValueError("offer_not_found")
            if offer_check['status'] != 'active':
                raise ValueError(f"offer_already_{offer_check['status']}")
            if offer_check['expires_at'] and datetime.now(timezone.utc) > offer_check['expires_at']:
                await conn.execute("UPDATE offers SET status = 'expired' WHERE id = %s", (offer_id,))
                await conn.commit()
                raise ValueError("offer_expired")

            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (author_telegram_id,))
                    author_row = await cur.fetchone()
                    await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (responder_telegram_id,))
                    responder_row = await cur.fetchone()
                if not author_row:
                    raise ValueError("author_not_found")
                if not responder_row:
                    raise ValueError("responder_not_found")
                author_id = author_row['id']
                responder_id = responder_row['id']
                if author_id == responder_id:
                    raise ValueError("cannot_fulfill_own_request")

                # Блокируем обоих пользователей в строго восходящем порядке ID (защита от дедлоков)
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        "SELECT id FROM users WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
                        (author_id, responder_id)
                    )
                    await cur.fetchall()

                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM offers WHERE id = %s FOR UPDATE", (offer_id,))
                    offer = await cur.fetchone()

                if offer['seller_id'] != author_id:
                    raise ValueError("not_request_author")
                if offer['status'] != 'active':
                    raise ValueError(f"offer_already_{offer['status']}")
                if offer['expires_at'] and datetime.now(timezone.utc) > offer['expires_at']:
                    await conn.execute("UPDATE offers SET status = 'expired' WHERE id = %s", (offer_id,))
                    raise ValueError("offer_expired")

                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM users WHERE id = %s", (author_id,))
                    author = await cur.fetchone()
                    await cur.execute("SELECT * FROM users WHERE id = %s", (responder_id,))
                    responder = await cur.fetchone()

                from app.config import SUPER_ADMIN_ID
                price = Decimal(str(offer['price']))
                tx_id = None
                if price > 0:
                    if author['telegram_id'] != SUPER_ADMIN_ID and author['balance'] < price:
                        raise ValueError("insufficient_funds")

                    await conn.execute("UPDATE users SET balance = balance - %s WHERE id = %s", (price, author['id']))
                    await conn.execute(
                        """UPDATE users
                           SET balance = balance + %s,
                               grace_credit_used = CASE WHEN balance + %s >= 0 THEN FALSE ELSE grace_credit_used END
                           WHERE id = %s""",
                        (price, price, responder['id'])
                    )
                    comment = f"Оплата по запросу: {offer['title']}"
                    tx_cur = await conn.execute(
                        "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment, offer_id) VALUES (%s, %s, %s, 'purchase', %s, %s) RETURNING id",
                        (author['id'], responder['id'], price, comment, offer_id)
                    )
                    tx_row = await tx_cur.fetchone()
                    tx_id = tx_row[0] if tx_row else None
                    await conn.execute("UPDATE users SET transaction_count = transaction_count + 1 WHERE id IN (%s, %s)", (author['id'], responder['id']))

                new_quantity = max(0, int(offer['quantity']) - 1)
                init_quantity = int(offer['initial_quantity']) if offer.get('initial_quantity') is not None else int(offer['quantity'])
                new_status = 'sold' if new_quantity <= 0 else 'active'
                await conn.execute(
                    "UPDATE offers SET quantity = %s, initial_quantity = %s, status = %s, buyer_id = %s WHERE id = %s",
                    (new_quantity, init_quantity, new_status, responder['id'], offer_id)
                )
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM offers WHERE id = %s", (offer_id,))
                    updated_offer = await cur.fetchone()

                return {
                    "offer": updated_offer,
                    "author": author,
                    "responder": responder,
                    "price": price,
                    "remaining_quantity": new_quantity,
                    "transaction_id": tx_id,
                }

    async def cancel_offer(self, offer_id: int, user_telegram_id: int) -> bool:
        """
        Отменяет объявление. Отменить может либо продавец, либо администратор.
        Возвращает True в случае успеха.
        """
        user = await self.get_user(telegram_id=user_telegram_id)
        if not user:
            return False
        
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT * FROM offers WHERE id = %s FOR UPDATE", (offer_id,))
                    offer = await cur.fetchone()
                if not offer:
                    return False
                
                # Проверяем права: либо создатель (seller_id), либо админ
                if offer['seller_id'] != user['id'] and not user['is_admin']:
                    return False
                
                if offer['status'] != 'active':
                    return False
                
                await conn.execute("UPDATE offers SET status = 'cancelled' WHERE id = %s", (offer_id,))
                return True

    async def get_user_commitments(self, telegram_id: int) -> Dict[str, Any]:
        """Возвращает обязательства пользователя:
        - active_selling_count: число активных лотов на бирже
        - owed_by_me: список незакрытых продаж (нужно выполнить услугу/передать товар)
        - owed_to_me: список незакрытых покупок (мне должны предоставить)
        - owed_to_me_count: общее число незакрытых покупок
        """
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (telegram_id,))
                user = await cur.fetchone()
                if not user:
                    return {"active_selling_count": 0, "owed_by_me": [], "owed_to_me": [], "owed_to_me_count": 0}

                await cur.execute(
                    "SELECT COUNT(*) as cnt FROM offers WHERE seller_id = %s AND status = 'active'",
                    (user['id'],)
                )
                row = await cur.fetchone()
                active_count = row['cnt'] if row else 0

                await cur.execute(
                    """SELECT t.id,
                              COALESCE(NULLIF(REGEXP_REPLACE(COALESCE(t.comment, ''), '^(Покупка товара|Оплата по запросу):\s*', ''), ''), 'Товар на бирже') AS title,
                              t.amount AS price,
                              b.username AS buyer_username
                       FROM transactions t
                       LEFT JOIN users b ON t.from_user_id = b.id
                       WHERE t.to_user_id = %s AND t.type = 'purchase' AND t.fulfilled_at IS NULL
                       ORDER BY t.created_at DESC LIMIT 5""",
                    (user['id'],)
                )
                owed_by_me = await cur.fetchall()

                await cur.execute(
                    """SELECT t.id,
                              COALESCE(NULLIF(REGEXP_REPLACE(COALESCE(t.comment, ''), '^(Покупка товара|Оплата по запросу):\s*', ''), ''), 'Товар на бирже') AS title,
                              t.amount AS price,
                              s.username AS seller_username
                       FROM transactions t
                       LEFT JOIN users s ON t.to_user_id = s.id
                       WHERE t.from_user_id = %s AND t.type = 'purchase' AND t.fulfilled_at IS NULL
                       ORDER BY t.created_at DESC LIMIT 5""",
                    (user['id'],)
                )
                owed_to_me = await cur.fetchall()

                await cur.execute(
                    "SELECT COUNT(*) as cnt FROM transactions WHERE from_user_id = %s AND type = 'purchase' AND fulfilled_at IS NULL",
                    (user['id'],)
                )
                cnt_row = await cur.fetchone()
                owed_to_me_count = cnt_row['cnt'] if cnt_row else 0

                return {
                    "active_selling_count": active_count,
                    "owed_by_me": owed_by_me or [],
                    "owed_to_me": owed_to_me or [],
                    "owed_to_me_count": owed_to_me_count,
                }

    async def get_buyer_offer_purchase_tx_id(self, offer_id: int, buyer_telegram_id: int) -> Optional[int]:
        """Возвращает ID последней покупки пользователя по указанному объявлению (если была)."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """SELECT t.id
                       FROM transactions t
                       JOIN users u ON u.id = t.from_user_id
                       WHERE t.offer_id = %s AND u.telegram_id = %s AND t.type = 'purchase'
                       ORDER BY t.id DESC LIMIT 1""",
                    (offer_id, buyer_telegram_id),
                )
                row = await cur.fetchone()
                return int(row[0]) if row else None

    async def get_buyer_pending_deals(self, buyer_telegram_id: int, limit: int = 15):
        """Возвращает незакрытые покупки пользователя с данными продавца."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (buyer_telegram_id,))
                user = await cur.fetchone()
                if not user:
                    return []
                await cur.execute(
                    """SELECT t.id,
                              COALESCE(NULLIF(REGEXP_REPLACE(COALESCE(t.comment, ''), '^(Покупка товара|Оплата по запросу):\s*', ''), ''), 'Товар на бирже') AS title,
                              t.amount AS price,
                              t.created_at,
                              s.id AS seller_id,
                              s.telegram_id AS seller_telegram_id,
                              s.username AS seller_username,
                              o.delivery_link AS delivery_link
                       FROM transactions t
                       LEFT JOIN users s ON t.to_user_id = s.id
                       LEFT JOIN offers o ON o.id = t.offer_id
                       WHERE t.from_user_id = %s AND t.type = 'purchase' AND t.fulfilled_at IS NULL
                       ORDER BY t.created_at DESC
                       LIMIT %s""",
                    (user['id'], limit),
                )
                return await cur.fetchall() or []

    async def get_purchase_deal(self, tx_id: int) -> Optional[Dict[str, Any]]:
        """Возвращает полную информацию о сделке покупки по ID транзакции."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT t.id,
                              COALESCE(NULLIF(REGEXP_REPLACE(COALESCE(t.comment, ''), '^(Покупка товара|Оплата по запросу):\s*', ''), ''), 'Товар на бирже') AS title,
                              t.amount AS price,
                              t.created_at,
                              t.fulfilled_at,
                              COALESCE(t.offer_id, lo.id) AS offer_id,
                              COALESCE(o.chat_id, lo.chat_id) AS offer_chat_id,
                              COALESCE(o.message_id, lo.message_id) AS offer_message_id,
                              b.id AS buyer_id,
                              b.telegram_id AS buyer_telegram_id,
                              b.username AS buyer_username,
                              s.id AS seller_id,
                              s.telegram_id AS seller_telegram_id,
                              s.username AS seller_username
                       FROM transactions t
                       LEFT JOIN users b ON t.from_user_id = b.id
                       LEFT JOIN users s ON t.to_user_id = s.id
                       LEFT JOIN offers o ON o.id = t.offer_id
                       LEFT JOIN LATERAL (
                           SELECT o2.id, o2.chat_id, o2.message_id
                           FROM offers o2
                           WHERE t.offer_id IS NULL
                             AND o2.seller_id = t.to_user_id
                             AND LOWER(TRIM(o2.title)) = LOWER(TRIM(REGEXP_REPLACE(COALESCE(t.comment, ''), '^(Покупка товара|Оплата по запросу):\s*', '')))
                           ORDER BY o2.created_at DESC
                           LIMIT 1
                       ) lo ON TRUE
                       WHERE t.id = %s AND t.type = 'purchase'""",
                    (tx_id,),
                )
                return await cur.fetchone()

    async def mark_deal_fulfilled(self, tx_id: int, buyer_telegram_id: int) -> Optional[Dict[str, Any]]:
        """Атомарно отмечает покупку как полученную (fulfilled_at = NOW())."""
        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT id FROM users WHERE telegram_id = %s", (buyer_telegram_id,))
                    buyer = await cur.fetchone()
                    if not buyer:
                        return None
                    await cur.execute(
                        """UPDATE transactions
                           SET fulfilled_at = CURRENT_TIMESTAMP
                           WHERE id = %s AND type = 'purchase' AND from_user_id = %s AND fulfilled_at IS NULL
                           RETURNING id""",
                        (tx_id, buyer['id']),
                    )
                    updated = await cur.fetchone()
                    if not updated:
                        return None
        return await self.get_purchase_deal(tx_id)

    async def get_feedback_tag_rule(self) -> Optional[Dict[str, Any]]:
        """Находит активное правило хэштега для отзывов (feedback / фидбэк / отзыв)."""
        from app.services.deal_reviews import pick_feedback_rule
        rules = await self.get_active_tag_rules()
        return pick_feedback_rule(rules)

    async def has_deal_review(self, tx_id: int) -> bool:
        """Проверяет, оставлен ли уже отзыв для данной покупки."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1 FROM deal_reviews WHERE transaction_id = %s LIMIT 1", (tx_id,))
                return (await cur.fetchone()) is not None

    async def save_deal_review(
        self,
        tx_id: int,
        buyer_id: int,
        seller_id: Optional[int],
        offer_title: str,
        review_text: str,
        hashtag: str,
        group_message_id: Optional[int] = None,
        reward_amount=0,
        offer_id: Optional[int] = None,
        offer_chat_id: Optional[int] = None,
        offer_message_id: Optional[int] = None,
    ) -> Optional[int]:
        """Сохраняет отзыв по сделке в БД (не более одного отзыва на транзакцию)."""
        from decimal import Decimal
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """INSERT INTO deal_reviews
                           (transaction_id, buyer_id, seller_id, offer_title, review_text, hashtag,
                            group_message_id, reward_amount, offer_id, offer_chat_id, offer_message_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (transaction_id) DO NOTHING
                       RETURNING id""",
                    (
                        tx_id,
                        buyer_id,
                        seller_id,
                        offer_title,
                        review_text,
                        hashtag,
                        group_message_id,
                        Decimal(str(reward_amount or 0)),
                        offer_id,
                        offer_chat_id,
                        offer_message_id,
                    ),
                )
                row = await cur.fetchone()
                return row[0] if row else None

    async def update_deal_review_reward(
        self,
        tx_id: int,
        reward_amount,
        group_message_id: Optional[int] = None,
    ) -> None:
        """Обновляет сумму начисленного бонуса и message_id опубликованного отзыва."""
        from decimal import Decimal
        async with self.pool.connection() as conn:
            await conn.execute(
                """UPDATE deal_reviews
                   SET reward_amount = %s,
                       group_message_id = COALESCE(%s, group_message_id)
                   WHERE transaction_id = %s""",
                (Decimal(str(reward_amount or 0)), group_message_id, tx_id),
            )

    async def get_seller_reviews(self, seller_id: int, limit: int = 5, offset: int = 0):
        """Возвращает отзывы о сделках продавца с безопасным fallback на ссылки оффера."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT r.*,
                              b.username AS buyer_username,
                              b.telegram_id AS buyer_telegram_id,
                              COALESCE(o.chat_id, r.offer_chat_id) AS offer_chat_id,
                              COALESCE(o.message_id, r.offer_message_id) AS offer_message_id
                       FROM deal_reviews r
                       LEFT JOIN users b ON r.buyer_id = b.id
                       LEFT JOIN offers o ON o.id = r.offer_id
                       WHERE r.seller_id = %s
                       ORDER BY r.created_at DESC
                       LIMIT %s OFFSET %s""",
                    (seller_id, limit, offset),
                )
                return await cur.fetchall() or []

    async def get_seller_reviews_count(self, seller_id: int) -> int:
        """Возвращает общее число отзывов, оставленных о продавце."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT COUNT(*) FROM deal_reviews WHERE seller_id = %s", (seller_id,))
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def get_offer_reviews(self, offer_id: int, limit: int = 5, offset: int = 0):
        """Возвращает отзывы по конкретному объявлению (по offer_id)."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT r.*,
                              b.username AS buyer_username,
                              b.telegram_id AS buyer_telegram_id,
                              COALESCE(o.chat_id, r.offer_chat_id) AS offer_chat_id,
                              COALESCE(o.message_id, r.offer_message_id) AS offer_message_id
                       FROM deal_reviews r
                       LEFT JOIN users b ON r.buyer_id = b.id
                       LEFT JOIN offers o ON o.id = r.offer_id
                       WHERE r.offer_id = %s
                       ORDER BY r.created_at DESC
                       LIMIT %s OFFSET %s""",
                    (offer_id, limit, offset),
                )
                return await cur.fetchall() or []

    async def get_offer_reviews_count(self, offer_id: int) -> int:
        """Возвращает число отзывов по конкретному объявлению."""
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT COUNT(*) FROM deal_reviews WHERE offer_id = %s", (offer_id,))
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def get_seller_offers_with_group_posts(self, seller_id: int, limit: int = 30):
        """Возвращает активные и проданные лоты продавца, опубликованные в группе."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT id, seller_id, status, price, offer_type, chat_id, message_id
                       FROM offers
                       WHERE seller_id = %s
                         AND status IN ('active', 'sold')
                         AND chat_id IS NOT NULL
                         AND message_id IS NOT NULL
                       ORDER BY id DESC
                       LIMIT %s""",
                    (seller_id, limit),
                )
                return await cur.fetchall() or []

    async def get_user_public_profile(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Возвращает публичную сводку участника для карточки репутации (без приватных финансов)."""
        async with self.pool.connection() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """SELECT u.id,
                              u.telegram_id,
                              u.username,
                              (SELECT COUNT(*) FROM transactions t
                               WHERE t.to_user_id = u.id AND t.type = 'purchase') AS completed_sales_count,
                              (SELECT COUNT(*) FROM offers o
                               WHERE o.seller_id = u.id AND o.status = 'active') AS active_offers_count,
                              (SELECT COUNT(*) FROM deal_reviews r
                               WHERE r.seller_id = u.id) AS reviews_count
                       FROM users u
                       WHERE u.id = %s""",
                    (user_id,),
                )
                return await cur.fetchone()

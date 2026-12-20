# XBalanseBot/app/services/scheduler_jobs.py
# v1.6.0
# 2025-08-26 20:15:00
"""
Модуль для управления фоновыми задачами через APScheduler.

Версия 1.6.0:
- ИЗМЕНЕНИЕ: Полностью переписана логика определения участников в `handle_payment_for_event` и `handle_reminders_for_event`.
- Теперь используется гибридная модель: базовые подписчики + разовые регистрации/отмены из таблицы `event_registration_overrides`.
"""
import asyncio
import logging
import html
from aiogram.exceptions import TelegramRetryAfter
from datetime import datetime, date
from decimal import Decimal
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.base import JobLookupError
from psycopg.rows import dict_row
from zoneinfo import ZoneInfo

from app.database import db
from app.utils import format_amount, get_next_run_time
from app.config import CURRENCY_SYMBOL, GENERAL_ACTIVITY_ID, SYSTEM_FUND_USER_ID
from app.lexicon import LEXICON_RU

logger = logging.getLogger(__name__)
MOSCOW_TZ = ZoneInfo("Europe/Moscow")
MSK_LABEL = "MSK"

import inspect

# Защита от повторной отправки предварительного напоминания одному и тому же участнику на одно и то же вхождение события
_sent_advance_reminders: set[tuple[int, str, int]] = set()


async def schedule_event_jobs(event: dict, bot: Bot, scheduler: AsyncIOScheduler, now: datetime | None = None):
    """Планирует или перепланирует задачи для одного события (оплата и предварительные напоминания с учетом /remind)."""
    event_id = event['id']
    remove_event_jobs(event_id, scheduler)

    next_run = get_next_run_time(
        event_type=event['event_type'],
        event_date=event.get('event_date'),
        weekday_val=event.get('weekday'),
        event_time=event.get('event_time'),
        last_run=event.get('last_run'),
        end_date=event.get('end_date'),
        schedule_overrides=event.get('schedule_overrides'),
        now=now,
    )

    if not next_run or next_run < datetime.now(next_run.tzinfo):
        logger.info(f"Event {event_id} has no valid next run time in the future. Not scheduling.")
        return

    scheduler.add_job(
        run_event_payment, 'date', run_date=next_run,
        args=[event_id, bot, scheduler, next_run], id=f"event_payment_{event_id}"
    )
    logger.info(f"Scheduled payment for event {event_id} at {next_run}")

    from datetime import timedelta
    event_rem = int(event.get('reminder_time') or 0)
    if event_rem > 0:
        reminder_datetime = next_run - timedelta(minutes=event_rem)
        if reminder_datetime > datetime.now(reminder_datetime.tzinfo):
            scheduler.add_job(
                run_event_reminder, 'date', run_date=reminder_datetime,
                args=[event_id, bot, next_run, event_rem], id=f"event_reminder_{event_id}"
            )
            logger.info(f"Scheduled default reminder ({event_rem}m) for event {event_id} at {reminder_datetime}")

    # Планируем дополнительные задачи для персональных настроек /remind <минуты>
    custom_offsets: list[int] = []
    try:
        maybe_offsets = db.get_distinct_custom_reminder_offsets()
        if inspect.isawaitable(maybe_offsets):
            custom_offsets = await maybe_offsets
    except Exception as e:
        logger.warning(f"Could not fetch custom reminder offsets for event {event_id}: {e}")

    for custom_min in custom_offsets:
        if custom_min <= 0 or custom_min == event_rem:
            continue
        custom_dt = next_run - timedelta(minutes=custom_min)
        if custom_dt > datetime.now(custom_dt.tzinfo):
            job_id = f"event_reminder_{event_id}_custom_{custom_min}"
            scheduler.add_job(
                run_event_reminder, 'date', run_date=custom_dt,
                args=[event_id, bot, next_run, custom_min], id=job_id
            )
            logger.info(f"Scheduled custom reminder ({custom_min}m) for event {event_id} at {custom_dt}")


async def reschedule_all_event_jobs(bot: Bot, scheduler: AsyncIOScheduler):
    """Перепланирует все активные события (вызывается при изменении персонального времени /remind)."""
    if not scheduler:
        return
    try:
        events = await db.get_all_events()
        for ev in events:
            await schedule_event_jobs(ev, bot, scheduler)
    except Exception as e:
        logger.warning(f"Failed to reschedule all event jobs: {e}")


def remove_event_jobs(event_id: int, scheduler: AsyncIOScheduler):
    """Удаляет задачи для события из планировщика (включая персональные /remind-задачи)."""
    target_ids = {f"event_payment_{event_id}", f"event_reminder_{event_id}"}
    prefix = f"event_reminder_{event_id}_custom_"
    try:
        if hasattr(scheduler, "get_jobs"):
            for job in scheduler.get_jobs() or []:
                if getattr(job, "id", "").startswith(prefix):
                    target_ids.add(job.id)
    except Exception:
        pass

    for job_id in target_ids:
        try:
            scheduler.remove_job(job_id)
            logger.info(f"Removed job {job_id} from scheduler.")
        except JobLookupError:
            pass

async def _get_final_participants(event: dict, event_date: date) -> list:
    """Определяет финальный список участников события на конкретную дату."""
    activity_id = event['activity_id']
    event_id = event['id']

    # 1. Базовый список подписчиков
    if activity_id == GENERAL_ACTIVITY_ID:  # Общие события
        base_subscribers = await db.get_all_users()
    else:
        base_subscribers = await db.get_activity_subscribers(activity_id)

    base_subscriber_ids = {user['id'] for user in base_subscribers}

    # 2. Получаем исключения на дату (только если событие открыто для разового посещения / ручной записи)
    if event.get('allow_manual_registration', True):
        overrides = await db.get_event_overrides_for_date(event_id, event_date)
        manually_registered_ids = {ov['user_id'] for ov in overrides if ov['status'] == 'registered'}
        manually_unregistered_ids = {ov['user_id'] for ov in overrides if ov['status'] == 'unregistered'}
        final_participant_ids = (base_subscriber_ids - manually_unregistered_ids) | manually_registered_ids
    else:
        manually_registered_ids = set()
        final_participant_ids = base_subscriber_ids

    if not final_participant_ids:
        return []

    users = await db.get_users_by_ids(list(final_participant_ids))
    for u in users:
        u['is_single_visitor'] = (u['id'] not in base_subscriber_ids and u['id'] in manually_registered_ids)
    return users


async def run_event_payment(event_id: int, bot: Bot, scheduler: AsyncIOScheduler, scheduled_start_dt: datetime):
    """Выполняется по расписанию. Обрабатывает списания и перепланирует событие."""
    event = await db.get_event(event_id)
    if not event or not event['is_active']:
        logger.warning(f"Job run_event_payment for event {event_id} skipped: event not found or inactive.")
        return

    logger.info(f"Running payment job for event {event_id} ('{event['name'] or event['activity_name']}')")

    await handle_payment_for_event(bot, event, scheduled_start_dt)

    await db.update_event(event_id, last_run=datetime.now(MOSCOW_TZ))

    if event['event_type'] == 'recurring':
        from datetime import timedelta
        updated_event = await db.get_event(event_id)
        if updated_event:
            min_next_now = max(datetime.now(MOSCOW_TZ), scheduled_start_dt + timedelta(seconds=1))
            await schedule_event_jobs(updated_event, bot, scheduler, now=min_next_now)

async def run_event_reminder(event_id: int, bot: Bot, scheduled_start_dt: datetime, target_offset: int | None = None):
    """Выполняется по расписанию. Отправляет напоминания для заданного смещения в минутах (target_offset)."""
    event = await db.get_event(event_id)
    if not event or not event['is_active']:
        logger.warning(f"Job run_event_reminder for event {event_id} skipped: event not found or inactive.")
        return

    logger.info(f"Running reminder job for event {event_id} ('{event['name'] or event['activity_name']}', offset={target_offset}m)")

    await handle_reminders_for_event(bot, event, scheduled_start_dt, target_offset=target_offset)

async def _send_throttled_notifications(bot: Bot, notifications: list[tuple[int, str, object]], max_window_seconds: float = 270.0):
    """
    Плавно отправляет уведомления участникам события без перегрузки Telegram.
    - Если участников немного, отправляет с безопасной паузой (~10 сообщ./сек).
    - Если участников сотни, равномерно распределяет отправку в пределах 4.5–5 минут.
    - При получении TelegramRetryAfter (FloodWait 429) ждёт retry_after и повторяет отправку без потери сообщения.
    """
    total = len(notifications)
    if total == 0:
        return

    # Базовая пауза между отправками: минимум 0.08 сек (~12 сообщ./сек, в 2.5 раза ниже лимита Telegram),
    # а при сотнях участников — равномерное растягивание по окну до max_window_seconds (макс. 0.35 сек между сообщениями)
    if total <= 25:
        delay_sec = 0.08
    else:
        delay_sec = max(0.08, min(max_window_seconds / total, 0.35))

    for idx, (tg_id, text_msg, reply_kb) in enumerate(notifications):
        for attempt in range(3):
            try:
                await bot.send_message(tg_id, text_msg, parse_mode="HTML", reply_markup=reply_kb)
                break
            except TelegramRetryAfter as retry_err:
                wait_s = float(getattr(retry_err, "retry_after", 3)) + 1.0
                logger.warning(f"TelegramRetryAfter ({wait_s}s) while sending event notification to {tg_id}, sleeping and retrying...")
                await asyncio.sleep(wait_s)
            except Exception as e:
                logger.warning(f"Failed to send event notification to user {tg_id}: {e}")
                break
        if idx < total - 1 and delay_sec > 0:
            await asyncio.sleep(delay_sec)


def _format_admin_participants_footer(participants: list[dict]) -> str:
    """Формирует сводку по числу ожидаемых участников для напоминаний администратору."""
    total = len(participants)
    single_count = sum(1 for u in participants if u.get('is_single_visitor'))
    sub_count = total - single_count
    if single_count > 0:
        return (
            f"\n\n👥 <i>Ожидается участников: <b>{total}</b> "
            f"(по подписке: {sub_count}, разово: {single_count})</i>"
        )
    return f"\n\n👥 <i>Ожидается участников: <b>{total}</b></i>"


async def handle_payment_for_event(bot: Bot, event: dict, event_start_dt: datetime | None = None):
    """Обрабатывает списания для конкретного наступившего события."""
    event_name = event['name'] or event['activity_name']
    escaped_event_name = html.escape(event_name)
    sub_fee = Decimal(str(event['cost']))
    single_fee = Decimal(str(event['single_cost'])) if event.get('single_cost') is not None else sub_fee

    next_run_dt = event_start_dt or get_next_run_time(
        event['event_type'],
        event.get('event_date'),
        event.get('weekday'),
        event.get('event_time'),
        event.get('last_run'),
        event.get('end_date'),
        schedule_overrides=event.get('schedule_overrides'),
    )
    if not next_run_dt:
        logger.warning(f"Could not determine next run time for payment of event {event['id']}. Skipping.")
        return

    participants = await _get_final_participants(event, next_run_dt.date())
    if not participants:
        logger.info(f"No participants found for event {event['id']}, skipping payments.")
        return

    logger.info(f"Processing start notifications and payments for {len(participants)} users for event '{event_name}'.")

    from app.utils import safe_format_template
    start_reminder_tpl = LEXICON_RU["default_start_reminder"]
    try:
        maybe_tpl = db.get_setting('default_start_reminder_text', LEXICON_RU["default_start_reminder"])
        if inspect.isawaitable(maybe_tpl):
            loaded_tpl = await maybe_tpl
            if isinstance(loaded_tpl, str) and loaded_tpl.strip():
                start_reminder_tpl = loaded_tpl
    except Exception:
        pass
    event_description = event.get('description') or event.get('activity_description') or ''

    fund_user_id = SYSTEM_FUND_USER_ID
    admin_participants_footer = _format_admin_participants_footer(participants)
    notifications_to_send = []

    if sub_fee <= 0 and single_fee <= 0:
        for user in participants:
            payment_info = "Участие бесплатное — ждём вас!"
            notification_text = safe_format_template(
                start_reminder_tpl,
                event_name=escaped_event_name,
                event_description=html.escape(event_description),
                start_date=next_run_dt.strftime('%d.%m.%Y'),
                start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
                cost=format_amount(Decimal('0')),
                currency_symbol=CURRENCY_SYMBOL,
                link=event.get('link') or '—',
                payment_info=payment_info,
            )
            if user.get('is_admin'):
                notification_text += admin_participants_footer
            notifications_to_send.append((user['telegram_id'], notification_text, None))
        if notifications_to_send:
            await _send_throttled_notifications(bot, notifications_to_send)
        logger.info(f"Event {event['id']} has zero cost; sent {len(notifications_to_send)} start notifications without DB payment tx.")
        return

    async with db.pool.connection() as conn:
        async with conn.transaction():
            treasury_id = await db._get_or_create_treasury_id(conn)
            for user in participants:
                fee = single_fee if user.get('is_single_visitor') else sub_fee
                if fee <= 0:
                    payment_info = "Участие бесплатное — ждём вас!"
                    notification_text = safe_format_template(
                        start_reminder_tpl,
                        event_name=escaped_event_name,
                        event_description=html.escape(event_description),
                        start_date=next_run_dt.strftime('%d.%m.%Y'),
                        start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
                        cost=format_amount(fee),
                        currency_symbol=CURRENCY_SYMBOL,
                        link=event.get('link') or '—',
                        payment_info=payment_info,
                    )
                    if user.get('is_admin'):
                        notification_text += admin_participants_footer
                    notifications_to_send.append((user['telegram_id'], notification_text, None))
                    continue
                # 1. Проверяем прямую предоплату (билет) на эту дату
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        SELECT id, amount FROM event_prepayments
                        WHERE user_id = %s AND event_id = %s AND target_date = %s AND is_used = FALSE
                        FOR UPDATE
                        """,
                        (user['id'], event['id'], next_run_dt.date()),
                    )
                    prepay_row = await cur.fetchone()
                    if prepay_row:
                        await cur.execute(
                            "UPDATE event_prepayments SET is_used = TRUE WHERE id = %s",
                            (prepay_row['id'],),
                        )
                        paid_str = format_amount(Decimal(str(prepay_row['amount'])))
                        payment_info = f"✅ Занятие уже оплачено заранее ({paid_str} {CURRENCY_SYMBOL}). Повторного списания нет."
                        notification_text = safe_format_template(
                            start_reminder_tpl,
                            event_name=escaped_event_name,
                            event_description=html.escape(event_description),
                            start_date=next_run_dt.strftime('%d.%m.%Y'),
                            start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
                            cost=paid_str,
                            currency_symbol=CURRENCY_SYMBOL,
                            link=event.get('link') or '—',
                            payment_info=payment_info,
                        )
                        if user.get('is_admin'):
                            notification_text += admin_participants_footer
                        notifications_to_send.append((user['telegram_id'], notification_text, None))
                        continue

                    # 2. Проверяем абонемент на активность (остаток предоплаченных занятий)
                    if event['activity_id'] != GENERAL_ACTIVITY_ID:
                        await cur.execute(
                            """
                            SELECT id, remaining_sessions FROM activity_passes
                            WHERE user_id = %s AND activity_id = %s AND remaining_sessions > 0
                            FOR UPDATE
                            """,
                            (user['id'], event['activity_id']),
                        )
                        pass_row = await cur.fetchone()
                        if pass_row:
                            await cur.execute(
                                """
                                UPDATE activity_passes
                                SET remaining_sessions = remaining_sessions - 1, updated_at = NOW()
                                WHERE id = %s
                                RETURNING remaining_sessions
                                """,
                                (pass_row['id'],),
                            )
                            updated_pass = await cur.fetchone()
                            rem_left = int(updated_pass['remaining_sessions']) if updated_pass else 0
                            payment_info = f"🎟 Списано 1 занятие из абонемента (осталось занятий: {rem_left})."
                            notification_text = safe_format_template(
                                start_reminder_tpl,
                                event_name=escaped_event_name,
                                event_description=html.escape(event_description),
                                start_date=next_run_dt.strftime('%d.%m.%Y'),
                                start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
                                cost=format_amount(fee),
                                currency_symbol=CURRENCY_SYMBOL,
                                link=event.get('link') or '—',
                                payment_info=payment_info,
                            )
                            if user.get('is_admin'):
                                notification_text += admin_participants_footer
                            notifications_to_send.append((user['telegram_id'], notification_text, None))
                            continue

                # 3. Получаем текущий баланс и статус кредита с блокировкой строки
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT balance, grace_credit_used FROM users WHERE id = %s FOR UPDATE", (user['id'],))
                    db_user = await cur.fetchone()

                if not db_user:
                    continue

                balance = db_user['balance']
                grace_credit_used = db_user['grace_credit_used']

                if balance >= fee:
                    # Обычная оплата (быстро внутри БД-транзакции, зачисляем в Игровую казну treasury_id)
                    await conn.execute("UPDATE users SET balance = balance - %s WHERE id = %s", (fee, user['id']))
                    await conn.execute(
                        "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment) VALUES (%s, %s, %s, 'event_fee', %s)",
                        (user['id'], treasury_id, fee, f"Оплата за событие: {event_name}")
                    )
                    await conn.execute("UPDATE users SET transaction_count = transaction_count + 1 WHERE id = %s", (user['id'],))
                    await conn.execute(
                        "UPDATE users SET balance = balance + %s WHERE id = %s",
                        (fee, treasury_id)
                    )

                    payment_info = f"С вашего счета списано {format_amount(fee)} {CURRENCY_SYMBOL} за участие."
                    notification_text = safe_format_template(
                        start_reminder_tpl,
                        event_name=escaped_event_name,
                        event_description=html.escape(event_description),
                        start_date=next_run_dt.strftime('%d.%m.%Y'),
                        start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
                        cost=format_amount(fee),
                        currency_symbol=CURRENCY_SYMBOL,
                        link=event.get('link') or '—',
                        payment_info=payment_info,
                    )
                    if user.get('is_admin'):
                        notification_text += admin_participants_footer
                    notifications_to_send.append((user['telegram_id'], notification_text, None))

                elif not grace_credit_used:
                    from app.callbacks import GraceCreditAction
                    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

                    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(
                            text="💳 Взять кредит доверия",
                            callback_data=GraceCreditAction(event_id=event['id']).pack()
                        )
                    ]])

                    start_time_str = f"\n🕒 Начало: {next_run_dt.strftime('%d.%m.%Y в %H:%M')} ({MSK_LABEL})"
                    notification_text = (
                        f"⚠️ <b>Предстоящее событие: «{escaped_event_name}»</b>{start_time_str}\n\n"
                        f"❌ Недостаточно средств для участия (стоимость: <b>{format_amount(fee)} {CURRENCY_SYMBOL}</b>, ваш баланс: <b>{format_amount(balance)} {CURRENCY_SYMBOL}</b>).\n\n"
                        f"Вы можете воспользоваться разовым кредитом доверия из фонда, чтобы подтвердить участие и получить ссылку на событие."
                    )
                    notifications_to_send.append((user['telegram_id'], notification_text, keyboard))

                else:
                    notification_text = (
                        f"⚠️ <b>Предстоящее событие: «{escaped_event_name}»</b>\n\n"
                        f"❌ <b>Участие приостановлено.</b>\n"
                        f"Недостаточно средств для участия (стоимость: {format_amount(fee)} {CURRENCY_SYMBOL}), а лимит кредита доверия уже исчерпан.\n"
                        f"Пожалуйста, пополните ваш баланс для возобновления участия."
                    )
                    notifications_to_send.append((user['telegram_id'], notification_text, None))

    # Отправляем стартовые напоминания («Прямо сейчас начинаем!») ПОСЛЕ коммита БД-транзакции
    # с плавным распределением нагрузки (до 5 минут при сотнях участников) и защитой от FloodWait
    if notifications_to_send:
        await _send_throttled_notifications(bot, notifications_to_send)

    logger.info(f"Successfully processed start notifications and payments for event {event['id']}.")

async def handle_reminders_for_event(
    bot: Bot,
    event: dict,
    event_start_dt: datetime | None = None,
    target_offset: int | None = None,
):
    """
    Отправляет предварительные напоминания (Напоминание №1) подписчикам события
    с учетом персональной настройки /remind (custom_reminder_minutes у каждого участника).
    """
    event_default_rem = int(event.get('reminder_time') or 0)
    if event_default_rem <= 0 and target_offset is None:
        return

    next_run_dt = event_start_dt or get_next_run_time(
        event['event_type'],
        event.get('event_date'),
        event.get('weekday'),
        event.get('event_time'),
        event.get('last_run'),
        event.get('end_date'),
        schedule_overrides=event.get('schedule_overrides'),
    )
    if not next_run_dt:
        logger.warning(f"Could not determine next run time for reminder of event {event['id']}. Skipping.")
        return

    participants = await _get_final_participants(event, next_run_dt.date())
    if not participants:
        return

    event_name = event['name'] or event['activity_name']
    event_description = event['description'] or event['activity_description']

    from app.utils import safe_format_template
    reminder_text = event.get('reminder_text')
    if not reminder_text or reminder_text == ".":
        reminder_text = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])

    sub_fee = event['cost']
    single_fee = event['single_cost'] if event.get('single_cost') is not None else sub_fee

    occurrence_key = next_run_dt.isoformat()
    admin_participants_footer = _format_admin_participants_footer(participants)
    reminder_notifications = []

    for user in participants:
        custom_rem = user.get('custom_reminder_minutes')
        if custom_rem is not None:
            user_rem = int(custom_rem)
        else:
            user_rem = event_default_rem

        # Если у пользователя (или события по умолчанию) напоминание отключено (0 мин) — пропускаем
        if user_rem <= 0:
            continue

        # Если задача запущена под конкретное смещение target_offset — отправляем только тем, у кого совпало время
        if target_offset is not None and user_rem != target_offset:
            continue

        dedup_key = (int(event['id']), occurrence_key, int(user['id']))
        if target_offset is not None and dedup_key in _sent_advance_reminders:
            continue

        user_cost = single_fee if user.get('is_single_visitor') else sub_fee
        formatted_text = safe_format_template(
            reminder_text,
            event_name=html.escape(event_name or ''),
            event_description=html.escape(event_description or ''),
            start_date=next_run_dt.strftime('%d.%m.%Y'),
            start_time=next_run_dt.strftime('%H:%M') + f" ({MSK_LABEL})",
            cost=format_amount(user_cost),
            currency_symbol=CURRENCY_SYMBOL,
            reminder_minutes=user_rem,
            link=event.get('link') or ''
        )
        if user.get('is_admin'):
            formatted_text += admin_participants_footer
        if target_offset is not None:
            _sent_advance_reminders.add(dedup_key)
        reminder_notifications.append((user['telegram_id'], formatted_text, None))

    if reminder_notifications:
        logger.info(
            f"Sending {len(reminder_notifications)} advance reminders (offset={target_offset}) "
            f"for event '{event_name}'."
        )
        await _send_throttled_notifications(bot, reminder_notifications)

async def process_demurrage(bot: Bot):
    """Ежедневный процесс демерреджа."""
    logger.info("Checking daily demurrage process...")

    is_enabled = await db.get_setting('demurrage_enabled', '0') == '1'
    if not is_enabled:
        logger.info("Demurrage is disabled. Skipping.")
        return

    try:
        interval_str = await db.get_setting('demurrage_interval_days', '1')
        interval = int(interval_str)
        last_run_str = await db.get_setting('demurrage_last_run', '1970-01-01')
        last_run_date = datetime.strptime(last_run_str, '%Y-%m-%d').date()

        days_since_last_run = (date.today() - last_run_date).days

        if days_since_last_run < interval:
            logger.info(f"Demurrage check: {days_since_last_run}/{interval} days passed. Skipping.")
            return

        logger.info("Demurrage interval passed. Starting process...")

        rate_str = await db.get_setting('demurrage_rate', '1.0')
        rate = Decimal(rate_str) / 100
        if rate <= 0:
            logger.info(f"Demurrage rate is zero or negative ({rate_str}%). Skipping.")
            return
    except (ValueError, TypeError) as e:
        logger.error(f"Could not get or parse demurrage settings: {e}")
        return

    try:
        users_processed = 0
        total_demurrage = Decimal('0')
        last_processed_id = 0
        batch_size = 100
        fund_user_id = SYSTEM_FUND_USER_ID
        comment_text = f"Демерредж {rate*100}%"

        import asyncio

        while True:
            updates_to_run = []
            inserts_to_run = []
            batch_demurrage = Decimal('0')

            async with db.pool.connection() as conn:
                async with conn.transaction():
                    # Блокируем счет Фонда (id = 0) первым, соблюдая строгий восходящий порядок ID и исключая Deadlock:
                    await conn.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (fund_user_id,))
                    async with conn.cursor(row_factory=dict_row) as cur:
                        await cur.execute(
                            "SELECT id, balance FROM users WHERE balance > 0 AND telegram_id != 0 AND id > %s ORDER BY id LIMIT %s FOR UPDATE",
                            (last_processed_id, batch_size)
                        )
                        users_batch = await cur.fetchall()

                    if not users_batch:
                        break

                    from decimal import ROUND_HALF_UP
                    for user in users_batch:
                        last_processed_id = user['id']
                        if user['balance'] <= 0:
                            continue
                        raw_cut = (user['balance'] * rate).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                        # Минимальный срез 1 Ӫ — проектное решение (1 Ӫ ≈ 1 RUB): отключение накопительной функции
                        # для оставленных микробалансов без использования дробных копеек
                        demurrage_amount = min(user['balance'], max(Decimal('1'), raw_cut))

                        updates_to_run.append((demurrage_amount, user['id']))
                        inserts_to_run.append((user['id'], fund_user_id, demurrage_amount, "demurrage", comment_text))

                        batch_demurrage += demurrage_amount

                    if updates_to_run:
                        async with conn.cursor() as batch_cur:
                            await batch_cur.executemany("UPDATE users SET balance = balance - %s WHERE id = %s", updates_to_run)
                            await batch_cur.executemany(
                                "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment) VALUES (%s, %s, %s, %s, %s)",
                                inserts_to_run
                            )

                        await conn.execute("UPDATE users SET balance = balance + %s WHERE id = %s", (batch_demurrage, fund_user_id))

                        total_demurrage += batch_demurrage
                        users_processed += len(updates_to_run)

            await asyncio.sleep(0.05)

        await db.set_setting('demurrage_last_run', date.today().isoformat())

        if users_processed > 0:
            logger.info(f"Demurrage successfully processed for {users_processed} users. Total amount: {format_amount(total_demurrage)} {CURRENCY_SYMBOL}.")
        else:
            logger.info("No users with positive balance found. Demurrage process finished.")

    except Exception as e:
        logger.error(f"An error occurred during demurrage process. Error: {e}", exc_info=True)



async def process_scheduled_broadcasts(bot: Bot):
    """Проверяет и отправляет отложенные рассылки (/broadcast), сохранённые в БД PostgreSQL."""
    try:
        now = datetime.now(MOSCOW_TZ)
        due_broadcasts = await db.claim_due_scheduled_broadcasts(now)
        if not due_broadcasts:
            return

        from app.handlers.activity_handlers import _do_broadcast
        for b in due_broadcasts:
            try:
                await _do_broadcast(
                    bot,
                    b['activity_id'],
                    b['source_chat_id'],
                    b['source_message_id'],
                    b['admin_chat_id'],
                    target_activity_ids=b.get('target_activity_ids'),
                )
                await db.mark_scheduled_broadcast_status(b['id'], 'sent')
                logger.info(f"Scheduled broadcast #{b['id']} sent successfully.")
            except Exception as inner_err:
                logger.error(f"Failed to execute scheduled broadcast #{b['id']}: {inner_err}", exc_info=True)
                await db.mark_scheduled_broadcast_status(b['id'], 'failed')
    except Exception as e:
        logger.error(f"Error in process_scheduled_broadcasts: {e}", exc_info=True)


async def check_and_send_weekly_digest(bot: Bot):
    """Проверяет расписание и при необходимости публикует еженедельную афишу событий."""
    from app.services.events_digest import check_and_send_weekly_digest as _run_weekly_digest
    await _run_weekly_digest(bot)

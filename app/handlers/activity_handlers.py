# XBalanseBot/app/handlers/activity_handlers.py
# FULL FILE EMITTED: YES
# v3.4.0
# 2025-08-29 04:15:00
"""
Модуль для управления активностями и событиями (единый пользовательский интерфейс).

Версия 3.4.0:
- Полностью переведена логика обработки callback_data на использование фабрик
  из `app.callbacks`, что повышает надежность и читаемость кода.
- Улучшена обратная связь для пользователя при подписке/отписке на активность,
  теперь сообщение включает название активности.
- Удалены устаревшие методы парсинга callback_data на основе строк.

Версия 3.3.2:
- ИСПРАВЛЕНИЕ (Критическое): Устранена ошибка `TypeError: unhashable type: 'list'`
  в функции `start_edit_activity_field`. Некорректное присваивание `field = parts`
  заменено на `field = parts[2]` для правильного извлечения ключа из callback-данных.
- ИСПРАВЛЕНИЕ (Логика): Устранена ошибка в функции `process_activity_subscription`.
  Некорректное присваивание `action = parts` заменено на `action = parts[0]`, что
  позволяет теперь корректно подписываться на активности, а не только отписываться.
- ИСПРАВЛЕНИЕ (Логика): Устранена аналогичная ошибка в `process_manual_registration`.
  Теперь `action`, `event_id` и `event_date` корректно извлекаются из `callback_data`
  по индексам, восстанавливая функциональность ручной регистрации на события.
- ИСПРАВЛЕНИЕ (Предыдущее): Сохранено исправление `TypeError` в `process_activity_selection`.
  Вызов `int(callback.data.split("_")[-1])` оставлен для корректного извлечения ID.
- УЛУЧШЕНИЕ (Предыдущее): Сохранено изменение заголовка "События:" на "Ближайшие события:".
"""
import logging
import asyncio
from datetime import datetime, date, timedelta
from decimal import Decimal
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.keyboards import (
    get_activities_keyboard, confirm_delete_keyboard, get_activity_view_keyboard,
    get_event_view_keyboard, get_activity_edit_menu_keyboard, get_broadcast_confirm_keyboard,
    get_broadcast_schedule_keyboard, get_cancel_dialog_keyboard, get_activity_end_date_keyboard
)
import html
from app.states import ActivityCreationStates, ActivityEditStates, ActivityAnnounceStates, BroadcastStates
from app.database import db
from app.utils import is_admin, format_amount, get_next_run_time
from app.config import CURRENCY_SYMBOL, GENERAL_ACTIVITY_ID, MAIN_GROUP_ID
from app.lexicon import LEXICON_RU
from app.callbacks import (
    GeneralAction, ActivityAction, ActivityEditAction, EventAction,
    EventScheduleOverrideAction, ConfirmDeleteAction, PrepayAction
)
from app.services.media_cards import (
    TELEGRAM_CAPTION_LIMIT,
    CAPTION_SAFE_LIMIT,
    caption_overflow_warning,
    caption_plain_length,
    effective_event_photo_id,
    safe_edit_or_replace_text,
    send_or_edit_media_card,
)
from app.utils import (
    is_admin, format_amount, get_next_run_time, get_next_run_info,
    get_recurring_occurrence_entries, format_weekdays, format_weekdays_full,
    safe_format_template, MOSCOW_TZ, WEEKDAYS_SHORT_RU, WEEKDAYS_FULL_RU,
)

router = Router()
logger = logging.getLogger(__name__)

MSK_LABEL = "MSK"

def _estimate_activity_card_overhead(name: str) -> int:
    """Оценивает длину служебного текста карточки активности (название, заголовок событий, счётчик)."""
    skeleton = (
        LEXICON_RU["msg_activity_details_header"].format(name=name or "", description="")
        + "👥 Подписчиков: 999\n\n"
        + LEXICON_RU["msg_activity_upcoming_events"]
    )
    return caption_plain_length(skeleton)

# --- REUSABLE FUNCTIONS ---

async def show_activities_list(target: Message | CallbackQuery):
    """
    Универсальная функция для отображения списка активностей.
    Корректно обрабатывает и сообщения, и колбэки.
    """
    user_id = target.from_user.id
    user_is_admin = await is_admin(user_id)

    activities = await db.get_all_activities()
    user_subscriptions = await db.get_user_subscriptions(user_id)
    user_subscriptions_ids = {sub['activity_id'] for sub in user_subscriptions}

    explanation_text = await db.get_setting('activities_description')
    if not explanation_text:
        explanation_text = LEXICON_RU["msg_activities_default_desc"]
    explanation_text = explanation_text.replace("\n\nВыберите направление:", "").replace("Выберите направление:", "").strip()

    explanation_text = safe_format_template(
        explanation_text,
        username=target.from_user.mention_html() if target.from_user else "Участник"
    )

    if not activities:
        explanation_text = LEXICON_RU["msg_activities_empty"]

    general_events = await db.get_events_for_activity(GENERAL_ACTIVITY_ID)
    general_events_count = sum(
        1
        for e in general_events
        if get_next_run_time(
            e['event_type'],
            e.get('event_date'),
            e.get('weekday'),
            e.get('event_time'),
            e.get('last_run'),
            e.get('end_date'),
            schedule_overrides=e.get('schedule_overrides'),
        ) is not None
    )

    keyboard = await get_activities_keyboard(
        activities,
        user_subscriptions_ids,
        user_is_admin,
        general_events_count=general_events_count,
    )

    if isinstance(target, Message):
        await target.answer(explanation_text, reply_markup=keyboard, parse_mode="HTML")
    elif isinstance(target, CallbackQuery):
        try:
            if target.message:
                await safe_edit_or_replace_text(target, explanation_text, reply_markup=keyboard, parse_mode="HTML")
        except TelegramBadRequest as e:
            logger.debug(f"Message not modified on show_activities_list: {e}")
        await target.answer()

MAX_PASS_SESSIONS = 24
PASS_PACK_SIZES = (4, 8, 12)


def _get_activity_pass_unit_price(events: list) -> Decimal | None:
    """Возвращает стоимость 1 занятия для абонемента по активным платным событиям активности."""
    prices: list[Decimal] = []
    for e in events:
        if get_next_run_time(
            e['event_type'],
            e.get('event_date'),
            e.get('weekday'),
            e.get('event_time'),
            e.get('last_run'),
            e.get('end_date'),
            schedule_overrides=e.get('schedule_overrides'),
        ) is None:
            continue
        cost_val = Decimal(str(e.get('cost') or 0))
        if cost_val > 0:
            prices.append(cost_val)
    return max(prices) if prices else None


async def _send_activity_details_message(target: Message | CallbackQuery, activity_id: int, user_id_override: int | None = None):
    """
    Внутренняя функция для отправки или редактирования сообщения с деталями активности.
    Вынесена для переиспользования и избежания ошибок.
    """
    user_id = user_id_override if user_id_override is not None else target.from_user.id
    message_to_use = target.message if isinstance(target, CallbackQuery) else target
    user_is_admin = await is_admin(user_id)

    activity = await db.get_activity(activity_id)
    if not activity:
        if isinstance(target, CallbackQuery):
            await target.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    events = await db.get_events_for_activity(activity_id)
    is_subscribed = await db.is_user_subscribed(user_id, activity_id)

    text = LEXICON_RU["msg_activity_details_header"].format(name=activity['name'], description=activity['description'] or LEXICON_RU["msg_activity_no_description"])

    if activity_id == GENERAL_ACTIVITY_ID:
        text = LEXICON_RU["msg_activity_general_events_desc"]

    if user_is_admin:
        if activity_id == GENERAL_ACTIVITY_ID:
            all_users = await db.get_all_users()
            text += f"👥 Участников (все пользователи): <b>{len(all_users)}</b>\n\n"
        else:
            subscribers = await db.get_activity_subscribers(activity_id)
            text += f"👥 Подписчиков: <b>{len(subscribers)}</b>\n\n"

    text += LEXICON_RU["msg_activity_upcoming_events"]

    actual_events_count = sum(
        1
        for e in events
        if get_next_run_time(
            e['event_type'],
            e.get('event_date'),
            e.get('weekday'),
            e.get('event_time'),
            e.get('last_run'),
            e.get('end_date'),
            schedule_overrides=e.get('schedule_overrides'),
        ) is not None
    )
    if not actual_events_count:
        text += LEXICON_RU["msg_activity_no_events"]

    prepay_on = await db.is_prepayment_enabled()
    pass_sessions = 0
    show_pass_button = False
    if activity_id != GENERAL_ACTIVITY_ID:
        pass_sessions = await db.get_activity_pass_sessions(user_id, activity_id)
        if prepay_on and _get_activity_pass_unit_price(events) is not None:
            show_pass_button = True

    if pass_sessions > 0:
        text += f"\n\n🎟 <i>Ваш абонемент: осталось <b>{pass_sessions}</b> зан. (списываются автоматически на старте).</i>"

    keyboard = await get_activity_view_keyboard(
        activity['name'],
        activity_id,
        events,
        is_subscribed,
        user_is_admin,
        show_pass_button=show_pass_button,
        pass_sessions=pass_sessions,
    )

    activity_photo_id = activity.get("photo_id")
    if isinstance(target, CallbackQuery):
        try:
            await send_or_edit_media_card(
                target,
                text,
                reply_markup=keyboard,
                photo_id=activity_photo_id,
                parse_mode="HTML",
            )
        except TelegramBadRequest as e:
            logger.warning(f"Message not modified on activity selection: {e}")
        finally:
            try:
                await target.answer()
            except Exception:
                pass
    else:
        await send_or_edit_media_card(
            message_to_use,
            text,
            reply_markup=keyboard,
            photo_id=activity_photo_id,
            parse_mode="HTML",
        )


# --- USER FLOW ---

@router.message(Command("activity", "activities", "afisha", ignore_case=True), F.chat.type == "private")
async def cmd_activity(message: Message):
    """Шаг 1: Показывает список всех активностей (категорий)."""
    await show_activities_list(message)

@router.callback_query(GeneralAction.filter(F.action == "back_to_activities"))
async def back_to_activities_list(callback: CallbackQuery):
    """Возвращает пользователя к списку активностей (Шаг 1)."""
    await show_activities_list(callback)

@router.callback_query(ActivityAction.filter(F.action == "view"))
async def process_activity_selection(callback: CallbackQuery, callback_data: ActivityAction):
    """Шаг 2: Показывает детали активности и список ее событий."""
    # activity_id теперь приходит напрямую из callback_data
    await _send_activity_details_message(callback, callback_data.activity_id)

@router.callback_query(EventAction.filter(F.action == "view_in_activity"))
async def process_event_selection_from_activity(callback: CallbackQuery, callback_data: EventAction):
    """Показывает карточку события в контексте активности (с регистрацией/отменой)."""
    await _view_event_from_activity(callback, callback_data)

# NOTE: EventAction(action='view') handler remains in event_handlers.py (global list /event).
# Here we keep a dedicated handler for activity-context cards with registration controls.
async def _view_event_from_activity(callback: CallbackQuery, callback_data: EventAction):
    """
    Шаг 3: Показывает детали конкретного события и кнопки управления регистрацией.
    """
    await show_event_card(callback, callback_data.event_id)


async def show_event_card(target: Message | CallbackQuery, event_id: int):
    """Универсально отображает карточку события (из колбэка или по deep-link /start event_N)."""
    user_telegram_id = target.from_user.id
    user_is_admin = await is_admin(user_telegram_id)

    event = await db.get_event(event_id)
    if not event:
        if isinstance(target, CallbackQuery):
            await target.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        else:
            await target.answer(LEXICON_RU["err_event_not_found"])
        return

    is_recurring = (event['event_type'] == 'recurring')
    next_run_dt, is_next_rescheduled, _ = get_next_run_info(
        event['event_type'], event.get('event_date'), event.get('weekday'),
        event.get('event_time'), event.get('last_run'), event.get('end_date'),
        schedule_overrides=event.get('schedule_overrides'),
    )

    if not next_run_dt:
        text = LEXICON_RU["msg_event_no_future_runs"]
        if user_is_admin:
            if event['activity_id'] == GENERAL_ACTIVITY_ID:
                subs_count = len(await db.get_all_users())
                text += f"\n\n👥 Участников (все пользователи): <b>{subs_count}</b>"
            else:
                subs_count = len(await db.get_activity_subscribers(event['activity_id']))
                text += f"\n\n👥 Подписчиков активности: <b>{subs_count}</b>"
        kb = InlineKeyboardBuilder()
        if user_is_admin:
            if is_recurring:
                kb.row(
                    InlineKeyboardButton(
                        text=LEXICON_RU["btn_event_schedule_override"],
                        callback_data=EventScheduleOverrideAction(
                            action="list", scope="ev", target_id=event_id, event_id=event_id, week=0
                        ).pack(),
                    )
                )
            kb.row(
                InlineKeyboardButton(text="✏️ Редактировать", callback_data=EventAction(action="edit_menu", event_id=event_id).pack()),
                InlineKeyboardButton(text="🗑️ Удалить", callback_data=EventAction(action="delete_confirm", event_id=event_id).pack())
            )
        kb.row(InlineKeyboardButton(text="⬅️ Назад к активности", callback_data=ActivityAction(action="view", activity_id=event['activity_id']).pack()))

        if isinstance(target, CallbackQuery):
            await safe_edit_or_replace_text(target, text, reply_markup=kb.as_markup(), parse_mode="HTML")
            try:
                await target.answer()
            except Exception:
                pass
        else:
            await target.answer(text, reply_markup=kb.as_markup(), parse_mode="HTML")
        return

    next_run_date = next_run_dt.date()
    event_name = event['name'] or event['activity_name']
    event_description = event['description'] or event['activity_description']

    schedule_str = LEXICON_RU["msg_event_schedule_not_determined"]
    if event['event_type'] == 'single' and event['event_date']:
        ev_wd = WEEKDAYS_FULL_RU[event['event_date'].weekday()].lower()
        date_full_str = f"{event['event_date'].strftime('%d.%m.%Y')} ({ev_wd}) в {event['event_date'].strftime('%H:%M')}"
        schedule_str = LEXICON_RU["msg_event_schedule_single"].format(date_str=date_full_str, msk_label=MSK_LABEL)
    elif is_recurring and event['weekday'] is not None and event['event_time'] is not None:
        next_wd = WEEKDAYS_FULL_RU[next_run_dt.weekday()].lower()
        if is_next_rescheduled:
            next_label = f"{next_run_dt.strftime('%d.%m.%Y')} ({next_wd}) в {next_run_dt.strftime('%H:%M')} ({MSK_LABEL}) 🔄 перенесено"
        else:
            next_label = f"{next_run_dt.strftime('%d.%m.%Y')} ({next_wd}) в {next_run_dt.strftime('%H:%M')} ({MSK_LABEL})"
        schedule_str = LEXICON_RU["msg_event_schedule_recurring"].format(
            weekdays=format_weekdays_full(event['weekday']),
            time_str=event['event_time'].strftime('%H:%M'),
            msk_label=MSK_LABEL,
            next_date_str=next_label,
        )
        now_msk = datetime.now(MOSCOW_TZ)
        upcoming_entries = get_recurring_occurrence_entries(
            weekday_val=event.get('weekday'),
            event_time=event.get('event_time'),
            start_date=now_msk.date(),
            end_date_window=now_msk.date() + timedelta(days=14),
            event_end_date=event.get('end_date'),
            schedule_overrides=event.get('schedule_overrides'),
        )
        exc_lines = []
        for ent in upcoming_entries:
            if ent["status"] == "rescheduled" and ent["effective_dt"] and ent["effective_dt"] >= now_msk:
                orig_d = ent["original_date"]
                eff_dt = ent["effective_dt"]
                owd = WEEKDAYS_SHORT_RU[orig_d.weekday()]
                if eff_dt.date() == orig_d:
                    exc_lines.append(f"  • {owd} {orig_d.strftime('%d.%m')}: в {eff_dt.strftime('%H:%M')} ({MSK_LABEL})")
                else:
                    nwd = WEEKDAYS_SHORT_RU[eff_dt.weekday()]
                    exc_lines.append(f"  • {owd} {orig_d.strftime('%d.%m')} → {nwd} {eff_dt.strftime('%d.%m в %H:%M')} ({MSK_LABEL})")
            elif ent["status"] == "cancelled" and ent["base_dt"] >= now_msk:
                orig_d = ent["original_date"]
                owd = WEEKDAYS_SHORT_RU[orig_d.weekday()]
                exc_lines.append(f"  • {owd} {orig_d.strftime('%d.%m')} — отменено")
        if exc_lines:
            schedule_str += "\n📌 Изменения на ближайшие 2 недели:\n" + "\n".join(exc_lines)

    sub_cost_str = format_amount(event['cost'])
    allow_single = bool(event.get('allow_manual_registration'))
    single_cost_val = event['single_cost'] if event.get('single_cost') is not None else event['cost']
    single_cost_str = format_amount(single_cost_val)

    if allow_single and event['activity_id'] != 1:
        cost_display = f"{sub_cost_str} {CURRENCY_SYMBOL} (по подписке)\n🎟 Разовое участие (без подписки): {single_cost_str} {CURRENCY_SYMBOL}"
    elif not allow_single and event['activity_id'] != 1:
        cost_display = f"{sub_cost_str} {CURRENCY_SYMBOL} (только по подписке)"
    else:
        cost_display = f"{sub_cost_str} {CURRENCY_SYMBOL}"

    escaped_event_desc = html.escape((event_description or "").strip())
    description_block = f"\n\n{escaped_event_desc}" if escaped_event_desc else ""
    text_parts = [
        LEXICON_RU["msg_event_details"].format(
            event_name=html.escape(event_name or ""),
            description_block=description_block,
            schedule_str=schedule_str,
            cost=cost_display,
        )
    ]

    is_subscribed_globally = await db.is_user_subscribed(user_telegram_id, event['activity_id'])
    prepay_on = await db.is_prepayment_enabled()
    existing_prepay = await db.get_event_prepayment(user_telegram_id, event_id, next_run_date)
    pass_sessions = (
        await db.get_activity_pass_sessions(user_telegram_id, event['activity_id'])
        if event['activity_id'] != GENERAL_ACTIVITY_ID
        else 0
    )
    sub_fee_dec = Decimal(str(event['cost'] or 0))
    single_fee_dec = Decimal(str(single_cost_val or 0))
    date_compact = next_run_date.strftime('%Y%m%d')

    keyboard = None
    if event['activity_id'] == GENERAL_ACTIVITY_ID or not allow_single:
        if existing_prepay:
            paid_str = format_amount(Decimal(str(existing_prepay['amount'])))
            text_parts.append(
                f"\n<i>✅ Оплачено заранее ({paid_str} {CURRENCY_SYMBOL}) на {next_run_date.strftime('%d.%m.%Y')} — повторного списания не будет.</i>"
            )
        elif event['activity_id'] == GENERAL_ACTIVITY_ID:
            text_parts.append(LEXICON_RU["msg_event_general_auto_notification"])
        elif is_subscribed_globally:
            if sub_fee_dec > 0 and pass_sessions > 0:
                text_parts.append(f"\n<i>🎟 Вы участвуете по подписке — на старте спишется 1 занятие из абонемента (осталось: {pass_sessions}).</i>")
            elif sub_fee_dec > 0:
                text_parts.append(f"\n<i>✅ Вы участвуете по подписке — {sub_cost_str} {CURRENCY_SYMBOL} спишутся в момент начала события.</i>")
            else:
                text_parts.append("\n<i>✅ Вы участвуете по подписке на активность (бесплатно).</i>")
        else:
            text_parts.append(LEXICON_RU["msg_event_needs_global_subscription"])

        keyboard_builder = InlineKeyboardBuilder()
        if (
            prepay_on
            and not existing_prepay
            and pass_sessions == 0
            and sub_fee_dec > 0
            and (event['activity_id'] == GENERAL_ACTIVITY_ID or is_subscribed_globally)
        ):
            keyboard_builder.row(
                InlineKeyboardButton(
                    text=f"💳 Оплатить сейчас ({sub_cost_str} {CURRENCY_SYMBOL})",
                    callback_data=PrepayAction(action="evt_ask", target_id=event_id, target_date=date_compact).pack(),
                )
            )
        if user_is_admin:
            if is_recurring:
                keyboard_builder.row(
                    InlineKeyboardButton(
                        text=LEXICON_RU["btn_event_schedule_override"],
                        callback_data=EventScheduleOverrideAction(
                            action="list", scope="ev", target_id=event_id, event_id=event_id, week=0
                        ).pack(),
                    )
                )
            keyboard_builder.row(
                InlineKeyboardButton(text="✏️ Редактировать", callback_data=EventAction(action="edit_menu", event_id=event_id).pack()),
                InlineKeyboardButton(text="🗑️ Удалить", callback_data=EventAction(action="delete_confirm", event_id=event_id).pack())
            )
        keyboard_builder.row(InlineKeyboardButton(text="⬅️ Назад к активности", callback_data=ActivityAction(action="view", activity_id=event['activity_id']).pack()))
        keyboard = keyboard_builder.as_markup()
    else:
        override = await db.get_user_event_override(user_telegram_id, event_id, next_run_date)

        status = "unregistered"
        if override:
            if override['status'] == 'registered': status = "registered_manual"
            elif override['status'] == 'unregistered': status = "cancelled_auto"
        elif is_subscribed_globally:
            status = "registered_auto"

        if existing_prepay and status in ("registered_auto", "registered_manual"):
            paid_str = format_amount(Decimal(str(existing_prepay['amount'])))
            text_parts.append(
                f"\n<i>✅ Оплачено заранее ({paid_str} {CURRENCY_SYMBOL}) на {next_run_date.strftime('%d.%m.%Y')} — повторного списания не будет.</i>"
            )
        elif status == "registered_auto":
            if sub_fee_dec > 0 and pass_sessions > 0:
                text_parts.append(f"\n<i>🎟 Вы участвуете по подписке — на старте спишется 1 занятие из абонемента (осталось: {pass_sessions}).</i>")
            elif sub_fee_dec > 0:
                text_parts.append(f"\n<i>✅ Вы участвуете по подписке — {sub_cost_str} {CURRENCY_SYMBOL} спишутся в момент начала события.</i>")
            else:
                text_parts.append("\n<i>✅ Вы участвуете по подписке (бесплатно).</i>")
        elif status == "registered_manual":
            if single_fee_dec > 0 and pass_sessions > 0:
                text_parts.append(f"\n<i>🎟 Вы записаны разово на {next_run_date.strftime('%d.%m.%Y')} — на старте спишется 1 занятие из абонемента (осталось: {pass_sessions}).</i>")
            elif single_fee_dec > 0:
                text_parts.append(f"\n<i>🎟 Вы записаны разово на {next_run_date.strftime('%d.%m.%Y')} — {single_cost_str} {CURRENCY_SYMBOL} спишутся в момент начала события.</i>")
            else:
                text_parts.append(f"\n<i>🎟 Вы записаны разово на {next_run_date.strftime('%d.%m.%Y')} (бесплатно).</i>")

        prepay_btn_text = None
        prepay_cb = None
        if prepay_on and not existing_prepay and pass_sessions == 0:
            if status == "registered_auto" and sub_fee_dec > 0:
                prepay_btn_text = f"💳 Оплатить сейчас ({sub_cost_str} {CURRENCY_SYMBOL})"
                prepay_cb = PrepayAction(action="evt_ask", target_id=event_id, target_date=date_compact).pack()
            elif status == "registered_manual" and single_fee_dec > 0:
                prepay_btn_text = f"💳 Оплатить сейчас ({single_cost_str} {CURRENCY_SYMBOL})"
                prepay_cb = PrepayAction(action="evt_ask", target_id=event_id, target_date=date_compact).pack()
            elif status == "unregistered" and single_fee_dec > 0:
                prepay_btn_text = f"💳 Записаться и оплатить сейчас ({single_cost_str} {CURRENCY_SYMBOL})"
                prepay_cb = PrepayAction(action="evt_ask", target_id=event_id, target_date=date_compact).pack()

        keyboard = await get_event_view_keyboard(
            event_id,
            event['activity_id'],
            next_run_date,
            status,
            user_is_admin,
            single_cost_str=f"{single_cost_str} {CURRENCY_SYMBOL}",
            is_recurring=is_recurring,
            prepay_button_text=prepay_btn_text,
            prepay_callback_data=prepay_cb,
        )

    if user_is_admin:
        if event['activity_id'] == GENERAL_ACTIVITY_ID:
            base_subscribers = await db.get_all_users()
        else:
            base_subscribers = await db.get_activity_subscribers(event['activity_id'])
        base_sub_ids = {u['id'] for u in base_subscribers}

        if event['activity_id'] == GENERAL_ACTIVITY_ID:
            text_parts.append(f"\n👥 <i>Ожидается участников: <b>{len(base_sub_ids)}</b> (все пользователи)</i>")
        elif not allow_single:
            text_parts.append(f"\n👥 <i>Подписчиков (ожидается участников): <b>{len(base_sub_ids)}</b></i>")
        else:
            overrides = await db.get_event_overrides_for_date(event_id, next_run_date)
            reg_ids = {ov['user_id'] for ov in overrides if ov['status'] == 'registered'}
            unreg_ids = {ov['user_id'] for ov in overrides if ov['status'] == 'unregistered'}
            active_sub_ids = base_sub_ids - unreg_ids
            single_only_ids = reg_ids - base_sub_ids
            cancelled_count = len(base_sub_ids & unreg_ids)
            expected_total = len(active_sub_ids | single_only_ids)

            breakdown = [f"по подписке: {len(active_sub_ids)}"]
            if single_only_ids:
                breakdown.append(f"разово: {len(single_only_ids)}")
            if cancelled_count:
                breakdown.append(f"отменили: {cancelled_count}")
            text_parts.append(
                f"\n👥 <i>Ожидается на {next_run_date.strftime('%d.%m')}: <b>{expected_total}</b> ({', '.join(breakdown)})</i>"
            )

    full_text = "\n".join(text_parts)
    event_photo_id = effective_event_photo_id(event)
    if isinstance(target, CallbackQuery):
        try:
            await send_or_edit_media_card(
                target,
                full_text,
                reply_markup=keyboard,
                photo_id=event_photo_id,
                parse_mode="HTML",
            )
        except TelegramBadRequest as e:
            logger.warning(f"Message not modified on event selection: {e}")
        finally:
            try:
                await target.answer()
            except Exception:
                pass
    else:
        await send_or_edit_media_card(
            target,
            full_text,
            reply_markup=keyboard,
            photo_id=event_photo_id,
            parse_mode="HTML",
        )

@router.callback_query(ActivityAction.filter(F.action == "unsubscribe_confirm"))
async def process_unsubscribe_confirm(callback: CallbackQuery, callback_data: ActivityAction):
    """Показывает диалог подтверждения отписки."""
    activity_id = callback_data.activity_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_unsubscribe_yes"],
            callback_data=ActivityAction(action="unsubscribe", activity_id=activity_id).pack()
        ),
        InlineKeyboardButton(
            text=LEXICON_RU["btn_unsubscribe_no"],
            callback_data=ActivityAction(action="view", activity_id=activity_id).pack()
        )
    )
    await safe_edit_or_replace_text(
        callback,
        LEXICON_RU["msg_unsubscribe_confirm"].format(activity_name=activity['name']),
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(ActivityAction.filter(F.action.in_({"subscribe", "unsubscribe"})))
async def process_activity_subscription(callback: CallbackQuery, callback_data: ActivityAction):
    """
    Обрабатывает подписку/отписку от всей активности.
    Улучшена обратная связь.
    """
    activity_id = callback_data.activity_id
    user_id = callback.from_user.id
    activity = await db.get_activity(activity_id) # Получаем данные активности для имени

    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    if callback_data.action == "subscribe":
        await db.add_subscription(user_id, activity_id)
        act_short = (activity['name'] or '')[:45]
        sub_alert = (
            f"✅ Вы подписались на «{act_short}»!\n\n"
            f"💰 Деньги за каждое платное событие списываются автоматически в момент его начала. "
            f"Напоминания и ссылки придут сюда."
        )
        await callback.answer(sub_alert[:200], show_alert=True)
    else: # action == "unsubscribe"
        await db.remove_subscription(user_id, activity_id)
        await callback.answer(LEXICON_RU["msg_activity_unsubscribed"].format(activity_name=activity['name']))
        # Undo message
        undo_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩️ Вернуть подписку", callback_data=ActivityAction(action="subscribe", activity_id=activity_id).pack())
        ]])
        await callback.message.answer(
            f"Вы успешно отписались от <b>{activity['name']}</b>.",
            reply_markup=undo_kb, parse_mode="HTML"
        )

    await _send_activity_details_message(callback, activity_id)


@router.callback_query(EventAction.filter(F.action.in_({"register", "cancel"})))
async def process_manual_registration(callback: CallbackQuery, callback_data: EventAction):
    """Обрабатывает разовую регистрацию или отмену."""
    event_id = callback_data.event_id
    raw_target_date = callback_data.target_date
    event_date: date | None = None
    if isinstance(raw_target_date, date):
        event_date = raw_target_date
    elif isinstance(raw_target_date, str) and raw_target_date:
        try:
            event_date = date.fromisoformat(raw_target_date)
        except ValueError:
            event_date = None
    user_telegram_id = callback.from_user.id

    if event_date is None:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    if callback_data.action == "register":
        is_subscribed = await db.is_user_subscribed(user_telegram_id, event['activity_id'])
        override = await db.get_user_event_override(user_telegram_id, event_id, event_date)

        if is_subscribed and override and override['status'] == 'unregistered':
            await db.remove_event_override(user_telegram_id, event_id, event_date)
        else:
            await db.set_event_override(user_telegram_id, event_id, event_date, 'registered')
        raw_fee = event['cost'] if is_subscribed else (
            event['single_cost'] if event.get('single_cost') is not None else event['cost']
        )
        fee_dec = Decimal(str(raw_fee or 0))
        if fee_dec > 0:
            fee_fmt = format_amount(fee_dec)
            reg_alert = (
                f"✅ Вы записаны на событие ({event_date.strftime('%d.%m')})!\n\n"
                f"💰 {fee_fmt} {CURRENCY_SYMBOL} спишутся автоматически в момент начала события. "
                f"Напоминание и ссылка придут в этот чат."
            )
        else:
            reg_alert = (
                f"✅ Вы записаны на событие ({event_date.strftime('%d.%m')})!\n\n"
                f"Участие бесплатное — напоминание и ссылка придут в этот чат."
            )
        await callback.answer(reg_alert[:200], show_alert=True)

    else: # action == "cancel"
        is_subscribed = await db.is_user_subscribed(user_telegram_id, event['activity_id'])
        if is_subscribed:
            await db.set_event_override(user_telegram_id, event_id, event_date, 'unregistered')
        else:
            await db.remove_event_override(user_telegram_id, event_id, event_date)
        await callback.answer(LEXICON_RU["msg_event_registration_cancelled"])
        # Undo message
        undo_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩️ Вернуть регистрацию", callback_data=EventAction(action="register", event_id=event_id, target_date=event_date.isoformat()).pack())
        ]])
        await callback.message.answer(
            f"Вы отменили участие в <b>{event['name'] or event['activity_name']}</b> на {event_date.strftime('%d.%m.%Y')}.",
            reply_markup=undo_kb, parse_mode="HTML"
        )

    # Обновляем карточку события в том же "activity"-контексте.
    await _view_event_from_activity(callback, EventAction(action="view_in_activity", event_id=event_id))


# --- PREPAYMENT FLOW (ACTIVITY PASSES & EVENT PAY-NOW) ---

@router.callback_query(PrepayAction.filter(F.action == "act_menu"))
async def show_activity_pass_menu(callback: CallbackQuery, callback_data: PrepayAction):
    """Показывает выбор пакета занятий (абонемента) для активности."""
    if not await db.is_prepayment_enabled():
        await callback.answer("Предоплата сейчас отключена.", show_alert=True)
        await _send_activity_details_message(callback, callback_data.target_id)
        return

    activity_id = callback_data.target_id
    activity = await db.get_activity(activity_id)
    if not activity or activity_id == GENERAL_ACTIVITY_ID:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    events = await db.get_events_for_activity(activity_id)
    unit_price = _get_activity_pass_unit_price(events)
    if unit_price is None:
        await callback.answer("В этой активности нет платных занятий.", show_alert=True)
        return

    user = await db.get_user(telegram_id=callback.from_user.id)
    balance_dec = Decimal(str(user['balance'])) if user else Decimal('0')
    current_rem = await db.get_activity_pass_sessions(callback.from_user.id, activity_id)
    available_slots = max(0, MAX_PASS_SESSIONS - current_rem)

    unit_fmt = format_amount(unit_price)
    bal_fmt = format_amount(balance_dec)
    text = (
        f"🎟 <b>Абонемент: {html.escape(activity['name'] or '')}</b>\n\n"
        f"💰 Стоимость 1 занятия: <b>{unit_fmt} {CURRENCY_SYMBOL}</b>\n"
        f"👛 Ваш баланс: <b>{bal_fmt} {CURRENCY_SYMBOL}</b>\n"
        f"📦 Сейчас в абонементе: <b>{current_rem}</b> зан. (макс. {MAX_PASS_SESSIONS})\n\n"
        f"<i>Оплаченные занятия списываются автоматически в момент начала события. "
        f"Обратно на баланс орфы не возвращаются, но занятия не сгорают при переносе или заблаговременной отмене.</i>"
    )

    kb = InlineKeyboardBuilder()
    added_any = False
    for pack in PASS_PACK_SIZES:
        if pack <= available_slots:
            total_fmt = format_amount(unit_price * pack)
            kb.row(
                InlineKeyboardButton(
                    text=f"🎟 {pack} занятий — {total_fmt} {CURRENCY_SYMBOL}",
                    callback_data=PrepayAction(action="act_ask", target_id=activity_id, count=pack).pack(),
                )
            )
            added_any = True

    if not added_any:
        text += f"\n\n✅ <i>У вас уже достигнут максимум ({MAX_PASS_SESSIONS} предоплаченных занятий).</i>"

    kb.row(InlineKeyboardButton(text="⬅️ Назад к активности", callback_data=ActivityAction(action="view", activity_id=activity_id).pack()))
    await safe_edit_or_replace_text(callback, text, reply_markup=kb.as_markup(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(PrepayAction.filter(F.action == "act_ask"))
async def confirm_activity_pass_purchase(callback: CallbackQuery, callback_data: PrepayAction):
    """Экран подтверждения покупки абонемента."""
    if not await db.is_prepayment_enabled():
        await callback.answer("Предоплата сейчас отключена.", show_alert=True)
        await _send_activity_details_message(callback, callback_data.target_id)
        return

    activity_id = callback_data.target_id
    pack = int(callback_data.count or 0)
    if pack not in PASS_PACK_SIZES:
        await callback.answer("Неверный размер абонемента.", show_alert=True)
        return

    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    events = await db.get_events_for_activity(activity_id)
    unit_price = _get_activity_pass_unit_price(events)
    if unit_price is None:
        await callback.answer("В этой активности нет платных занятий.", show_alert=True)
        return

    total_cost = unit_price * pack
    user = await db.get_user(telegram_id=callback.from_user.id)
    balance_dec = Decimal(str(user['balance'])) if user else Decimal('0')

    text = (
        f"🎟 <b>Подтверждение абонемента</b>\n\n"
        f"Активность: <b>{html.escape(activity['name'] or '')}</b>\n"
        f"Количество занятий: <b>{pack}</b>\n"
        f"К списанию сейчас: <b>{format_amount(total_cost)} {CURRENCY_SYMBOL}</b>\n"
        f"Ваш баланс: <b>{format_amount(balance_dec)} {CURRENCY_SYMBOL}</b>\n\n"
        f"<i>Орфы спишутся сразу и не возвращаются на баланс. "
        f"Занятия будут автоматически тратиться в момент начала событий.</i>"
    )
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=f"✅ Оплатить {format_amount(total_cost)} {CURRENCY_SYMBOL}",
            callback_data=PrepayAction(action="act_buy", target_id=activity_id, count=pack).pack(),
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=PrepayAction(action="act_menu", target_id=activity_id).pack(),
        )
    )
    await safe_edit_or_replace_text(callback, text, reply_markup=kb.as_markup(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(PrepayAction.filter(F.action == "act_buy"))
async def execute_activity_pass_purchase(callback: CallbackQuery, callback_data: PrepayAction):
    """Списывает орфы и начисляет занятия в абонемент."""
    if not await db.is_prepayment_enabled():
        await callback.answer("Предоплата сейчас отключена.", show_alert=True)
        await _send_activity_details_message(callback, callback_data.target_id)
        return

    activity_id = callback_data.target_id
    pack = int(callback_data.count or 0)
    if pack not in PASS_PACK_SIZES:
        await callback.answer("Неверный размер абонемента.", show_alert=True)
        return

    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    events = await db.get_events_for_activity(activity_id)
    unit_price = _get_activity_pass_unit_price(events)
    if unit_price is None:
        await callback.answer("В этой активности нет платных занятий.", show_alert=True)
        return

    total_cost = unit_price * pack
    ok, reason, new_rem = await db.purchase_activity_pass(
        telegram_id=callback.from_user.id,
        activity_id=activity_id,
        sessions_count=pack,
        total_cost=total_cost,
        activity_name=activity['name'] or f"Активность #{activity_id}",
        max_sessions=MAX_PASS_SESSIONS,
    )
    if not ok:
        if reason == "insufficient_funds":
            await callback.answer(
                f"❌ Недостаточно средств (нужно {format_amount(total_cost)} {CURRENCY_SYMBOL}).",
                show_alert=True,
            )
        elif reason == "limit_exceeded":
            await callback.answer(
                f"❌ Превышен лимит абонемента (макс. {MAX_PASS_SESSIONS} занятий, сейчас у вас {new_rem}).",
                show_alert=True,
            )
        else:
            await callback.answer("❌ Не удалось оформить абонемент. Попробуйте позже.", show_alert=True)
        return

    alert_text = (
        f"✅ Абонемент оформлен ({pack} зан. за {format_amount(total_cost)} {CURRENCY_SYMBOL})!\n\n"
        f"🎟 Осталось предоплаченных занятий: {new_rem}. Они спишутся автоматически в момент начала событий."
    )
    await callback.answer(alert_text[:200], show_alert=True)
    await _send_activity_details_message(callback, activity_id)


def _parse_compact_date(raw: str) -> date | None:
    if not raw or len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None


@router.callback_query(PrepayAction.filter(F.action == "evt_ask"))
async def confirm_event_prepayment(callback: CallbackQuery, callback_data: PrepayAction):
    """Экран подтверждения моментальной оплаты конкретного события."""
    if not await db.is_prepayment_enabled():
        await callback.answer("Предоплата сейчас отключена.", show_alert=True)
        await show_event_card(callback, callback_data.target_id)
        return

    event_id = callback_data.target_id
    target_date = _parse_compact_date(callback_data.target_date)
    if target_date is None:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    existing = await db.get_event_prepayment(callback.from_user.id, event_id, target_date)
    if existing:
        await callback.answer("✅ Это событие уже оплачено заранее.", show_alert=True)
        await show_event_card(callback, event_id)
        return

    is_subscribed = await db.is_user_subscribed(callback.from_user.id, event['activity_id'])
    allow_single = bool(event.get('allow_manual_registration'))
    if event['activity_id'] != GENERAL_ACTIVITY_ID and not allow_single and not is_subscribed:
        await callback.answer("Для участия в этом событии сначала подпишитесь на активность.", show_alert=True)
        return
    raw_fee = (
        event['cost']
        if (is_subscribed or event['activity_id'] == GENERAL_ACTIVITY_ID)
        else (event['single_cost'] if event.get('single_cost') is not None else event['cost'])
    )
    fee_dec = Decimal(str(raw_fee or 0))
    if fee_dec <= 0:
        await callback.answer("Это событие бесплатное — предоплата не требуется.", show_alert=True)
        await show_event_card(callback, event_id)
        return

    user = await db.get_user(telegram_id=callback.from_user.id)
    balance_dec = Decimal(str(user['balance'])) if user else Decimal('0')
    event_name = event['name'] or event['activity_name'] or "Событие"

    text = (
        f"💳 <b>Оплата события заранее</b>\n\n"
        f"Событие: <b>{html.escape(event_name)}</b>\n"
        f"Дата: <b>{target_date.strftime('%d.%m.%Y')}</b>\n"
        f"К списанию сейчас: <b>{format_amount(fee_dec)} {CURRENCY_SYMBOL}</b>\n"
        f"Ваш баланс: <b>{format_amount(balance_dec)} {CURRENCY_SYMBOL}</b>\n\n"
        f"<i>Орфы спишутся сразу, повторного списания на старте не будет. "
        f"Оплата не возвращается при отказе, но сохраняется при переносе даты события.</i>"
    )
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(
            text=f"✅ Оплатить {format_amount(fee_dec)} {CURRENCY_SYMBOL}",
            callback_data=PrepayAction(action="evt_buy", target_id=event_id, target_date=callback_data.target_date).pack(),
        )
    )
    kb.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=EventAction(action="view_in_activity", event_id=event_id).pack(),
        )
    )
    await safe_edit_or_replace_text(callback, text, reply_markup=kb.as_markup(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(PrepayAction.filter(F.action == "evt_buy"))
async def execute_event_prepayment(callback: CallbackQuery, callback_data: PrepayAction):
    """Проводит моментальную оплату конкретного события заранее."""
    if not await db.is_prepayment_enabled():
        await callback.answer("Предоплата сейчас отключена.", show_alert=True)
        await show_event_card(callback, callback_data.target_id)
        return

    event_id = callback_data.target_id
    target_date = _parse_compact_date(callback_data.target_date)
    if target_date is None:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    is_subscribed = await db.is_user_subscribed(callback.from_user.id, event['activity_id'])
    allow_single = bool(event.get('allow_manual_registration'))
    if event['activity_id'] != GENERAL_ACTIVITY_ID and not allow_single and not is_subscribed:
        await callback.answer("Для участия в этом событии сначала подпишитесь на активность.", show_alert=True)
        return
    raw_fee = (
        event['cost']
        if (is_subscribed or event['activity_id'] == GENERAL_ACTIVITY_ID)
        else (event['single_cost'] if event.get('single_cost') is not None else event['cost'])
    )
    fee_dec = Decimal(str(raw_fee or 0))
    if fee_dec <= 0:
        await callback.answer("Это событие бесплатное — предоплата не требуется.", show_alert=True)
        await show_event_card(callback, event_id)
        return

    register_override = (event['activity_id'] != GENERAL_ACTIVITY_ID and allow_single and not is_subscribed)
    event_name = event['name'] or event['activity_name'] or f"Событие #{event_id}"

    ok, reason = await db.purchase_event_prepayment(
        telegram_id=callback.from_user.id,
        event_id=event_id,
        target_date=target_date,
        amount=fee_dec,
        event_name=event_name,
        register_override=register_override,
    )
    if not ok:
        if reason == "already_prepaid":
            await callback.answer("✅ Это событие уже оплачено заранее.", show_alert=True)
            await show_event_card(callback, event_id)
        elif reason == "insufficient_funds":
            await callback.answer(
                f"❌ Недостаточно средств (нужно {format_amount(fee_dec)} {CURRENCY_SYMBOL}).",
                show_alert=True,
            )
        else:
            await callback.answer("❌ Не удалось выполнить оплату. Попробуйте позже.", show_alert=True)
        return

    fee_fmt = format_amount(fee_dec)
    alert_text = (
        f"✅ Оплачено {fee_fmt} {CURRENCY_SYMBOL} на {target_date.strftime('%d.%m.%Y')}!\n\n"
        f"В момент начала события повторного списания не будет — ссылка придёт в этот чат."
    )
    await callback.answer(alert_text[:200], show_alert=True)
    await show_event_card(callback, event_id)


# --- ADMIN FLOW: CREATE ACTIVITY ---

async def start_activity_creation(message: Message, state: FSMContext):
    """
    Запускает FSM-диалог для создания активности.
    """
    await state.set_state(ActivityCreationStates.waiting_for_name)
    await message.answer(LEXICON_RU["msg_activity_ask_name"], reply_markup=get_cancel_dialog_keyboard(), parse_mode="HTML")

@router.message(Command("create_act", ignore_case=True), F.chat.type == "private")
async def cmd_create_activity(message: Message, state: FSMContext):
    """Обработчик команды /create_act. Проверяет права и запускает FSM."""
    if not await is_admin(message.from_user.id):
        await message.reply(LEXICON_RU["err_no_admin_rights"])
        return
    await start_activity_creation(message, state)

@router.message(ActivityCreationStates.waiting_for_name)
async def process_activity_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text)
    await state.set_state(ActivityCreationStates.waiting_for_description)
    await message.answer(LEXICON_RU["msg_activity_ask_description"], reply_markup=get_cancel_dialog_keyboard(), parse_mode="HTML")

@router.message(ActivityCreationStates.waiting_for_description)
async def process_activity_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await state.set_state(ActivityCreationStates.waiting_for_end_date)
    await message.answer(LEXICON_RU["msg_activity_ask_end_date"], reply_markup=get_activity_end_date_keyboard(), parse_mode="HTML")


async def _finalize_activity_creation(target: Message | CallbackQuery, state: FSMContext, end_date):
    data = await state.get_data()
    user_id = target.from_user.id
    msg_obj = target.message if isinstance(target, CallbackQuery) else target
    try:
        activity_id = await db.create_activity(data['name'], data['description'], end_date)
        await state.clear()
        logger.info(f"Admin {user_id} created new activity {activity_id}: {data['name']}")
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=LEXICON_RU["btn_activity_create_event"], callback_data=ActivityAction(action="create_event_for", activity_id=activity_id).pack())]
        ])
        await msg_obj.answer(LEXICON_RU["msg_activity_created"].format(activity_name=data['name']), reply_markup=keyboard)
    except Exception as e:
        logger.error(f"Error creating activity: {e}")
        await msg_obj.answer(LEXICON_RU["err_activity_creation_failed"].format(activity_name=data['name']))
        await state.set_state(ActivityCreationStates.waiting_for_name)
        await msg_obj.answer(LEXICON_RU["msg_activity_ask_name_retry"])


@router.callback_query(ActivityAction.filter(F.action == "no_end_date"), ActivityCreationStates.waiting_for_end_date)
async def process_activity_no_end_date(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _finalize_activity_creation(callback, state, end_date=None)


@router.message(ActivityCreationStates.waiting_for_end_date)
async def process_activity_end_date(message: Message, state: FSMContext):
    end_date_str = message.text.lower().strip()
    end_date = None

    if end_date_str not in ('нет', '.', 'без ограничений'):
        normalized_date_str = end_date_str.replace(',', '.')
        try:
            end_date = datetime.strptime(normalized_date_str, "%d.%m.%Y").date()
        except ValueError:
            await message.reply(LEXICON_RU["err_activity_invalid_date"], reply_markup=get_activity_end_date_keyboard(), parse_mode="HTML")
            return

    await _finalize_activity_creation(message, state, end_date=end_date)

# --- ADMIN FLOW: INLINE EDIT/DELETE ACTIVITY ---

@router.callback_query(ActivityAction.filter(F.action == "edit_menu"))
async def show_activity_edit_menu(callback: CallbackQuery, callback_data: ActivityAction):
    """Отображает меню редактирования/удаления активности."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return

    activity_id = callback_data.activity_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    text = LEXICON_RU["msg_activity_edit_menu"].format(activity_name=activity['name'])
    if activity.get("photo_id"):
        text += "\n\n🖼 <i>Обложка установлена. Лимит подписи к фото в Telegram — 1024 символа.</i>"
    keyboard = get_activity_edit_menu_keyboard(activity_id, has_photo=bool(activity.get("photo_id")))
    await safe_edit_or_replace_text(callback, text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()

@router.callback_query(ActivityEditAction.filter(F.action.in_({"name", "description"})))
async def start_edit_activity_field(callback: CallbackQuery, state: FSMContext, callback_data: ActivityEditAction):
    """Запускает FSM для изменения поля активности (название/описание)."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return

    field = callback_data.action # 'name' or 'description'
    activity_id = callback_data.activity_id

    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    await state.update_data(activity_id=activity_id)
    prompts = {
        "name": (LEXICON_RU["msg_activity_edit_name"], ActivityEditStates.waiting_for_new_name, activity['name']),
        "description": (LEXICON_RU["msg_activity_edit_description"], ActivityEditStates.waiting_for_new_description, activity['description'])
    }

    prompt_text, new_state, current_value = prompts[field]
    await state.set_state(new_state)
    out_text = f"{prompt_text.format(current_value=html.escape(current_value or ''))}"
    if field == "description" and activity.get("photo_id"):
        act_overhead = _estimate_activity_card_overhead(activity.get("name") or "")
        base_max = max(0, CAPTION_SAFE_LIMIT - act_overhead)
        out_text += (
            f"\n\nℹ️ <i>У этой активности есть обложка. Лимит подписи в Telegram — {TELEGRAM_CAPTION_LIMIT} симв. "
            f"Название и служебные строки карточки занимают ещё ~{act_overhead} симв., поэтому "
            f"описание лучше держать до <b>~{base_max}</b> симв.</i>"
        )
    await safe_edit_or_replace_text(
        callback,
        out_text,
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(ActivityEditStates.waiting_for_new_name)
async def update_activity_name(message: Message, state: FSMContext):
    """Обрабатывает ввод нового названия и показывает обновленный вид."""
    data = await state.get_data()
    activity_id = data['activity_id']
    await db.update_activity(activity_id, name=message.text)
    await state.clear()
    await message.answer(LEXICON_RU["msg_activity_name_updated"])
    await _send_activity_details_message(message, activity_id)

@router.message(ActivityEditStates.waiting_for_new_description)
async def update_activity_description(message: Message, state: FSMContext):
    """Обрабатывает ввод нового описания и показывает обновленный вид."""
    data = await state.get_data()
    activity_id = data['activity_id']
    await db.update_activity(activity_id, description=message.text)
    await state.clear()
    updated_msg = LEXICON_RU["msg_activity_description_updated"]
    act = await db.get_activity(activity_id)
    if act and act.get("photo_id"):
        plain_len = caption_plain_length(message.text or "")
        act_overhead = _estimate_activity_card_overhead(act.get("name") or "")
        if plain_len + act_overhead > CAPTION_SAFE_LIMIT:
            updated_msg += "\n\n" + caption_overflow_warning(
                plain_len,
                card_overhead=act_overhead,
            )
    await message.answer(updated_msg, parse_mode="HTML")
    await _send_activity_details_message(message, activity_id)


@router.callback_query(ActivityEditAction.filter(F.action == "photo"))
async def start_edit_activity_photo(callback: CallbackQuery, state: FSMContext, callback_data: ActivityEditAction):
    """Запрашивает новую обложку (фото) для активности."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    activity_id = callback_data.activity_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return
    await state.set_state(ActivityEditStates.waiting_for_new_photo)
    await state.update_data(activity_id=activity_id)
    prompt = (
        f"🖼 <b>Обложка для активности «{html.escape(activity['name'])}»</b>\n\n"
        f"Отправьте картинку (как фото, не файлом). Она также будет использоваться "
        f"по умолчанию для событий внутри этой активности, если у них нет своей обложки.\n\n"
        f"ℹ️ <i>Помните о лимите Telegram: подпись к фото — не более {TELEGRAM_CAPTION_LIMIT} символов.</i>"
    )
    await safe_edit_or_replace_text(callback, prompt, reply_markup=get_cancel_dialog_keyboard(), parse_mode="HTML")
    await callback.answer()


@router.message(ActivityEditStates.waiting_for_new_photo, F.photo)
async def update_activity_photo(message: Message, state: FSMContext):
    """Сохраняет загруженную обложку активности и показывает обновлённую карточку."""
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    activity_id = data["activity_id"]
    photo_id = message.photo[-1].file_id
    await db.update_activity(activity_id, photo_id=photo_id)
    await state.clear()
    act = await db.get_activity(activity_id)
    note = "✅ Обложка активности сохранена."
    if act:
        desc_len = caption_plain_length(act.get("description") or "")
        act_overhead = _estimate_activity_card_overhead(act.get("name") or "")
        if desc_len + act_overhead > CAPTION_SAFE_LIMIT:
            note += "\n\n" + caption_overflow_warning(
                desc_len,
                card_overhead=act_overhead,
            )
    await message.answer(note, parse_mode="HTML")
    await _send_activity_details_message(message, activity_id)


@router.message(ActivityEditStates.waiting_for_new_photo)
async def update_activity_photo_invalid(message: Message):
    await message.answer(
        "Пожалуйста, отправьте именно картинку (как фото, не документом) или нажмите «Отмена».",
        reply_markup=get_cancel_dialog_keyboard(),
    )


@router.callback_query(ActivityEditAction.filter(F.action == "photo_del"))
async def delete_activity_photo(callback: CallbackQuery, callback_data: ActivityEditAction):
    """Удаляет обложку активности."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    activity_id = callback_data.activity_id
    await db.update_activity(activity_id, photo_id=None)
    await callback.answer("Обложка удалена")
    await _send_activity_details_message(callback, activity_id)

@router.callback_query(ActivityEditAction.filter(F.action == "delete_confirm"))
async def confirm_activity_deletion(callback: CallbackQuery, callback_data: ActivityEditAction):
    """Показывает подтверждение удаления активности."""
    activity_id = callback_data.activity_id
    if activity_id == GENERAL_ACTIVITY_ID:
        await callback.answer(LEXICON_RU["err_activity_cannot_delete"], show_alert=True)
        return

    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    await safe_edit_or_replace_text(
        callback,
        LEXICON_RU["msg_activity_delete_confirm"].format(activity_name=activity['name']),
        reply_markup=confirm_delete_keyboard("activity", activity_id),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(ConfirmDeleteAction.filter(F.item_type == "activity"))
async def process_activity_deletion(callback: CallbackQuery, callback_data: ConfirmDeleteAction):
    """Окончательно удаляет активность."""
    activity_id = callback_data.item_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_already_deleted"], show_alert=True)
        if callback.message: await show_activities_list(callback)
        return

    await db.delete_activity(activity_id)
    logger.warning(f"Admin {callback.from_user.id} deleted activity {activity_id}: {activity['name']}")
    await safe_edit_or_replace_text(callback, LEXICON_RU["msg_activity_deleted"].format(activity_name=activity['name']))
    await show_activities_list(callback)
    await callback.answer()


# --- ADMIN FLOW: BROADCAST ---

async def resolve_broadcast_recipients(activity_id: int, target_activity_ids: str | None = None) -> list:
    """Возвращает уникальный список получателей (дедупликация по telegram_id)."""
    raw = (target_activity_ids or "").strip().lower()
    if raw == "all" or activity_id == GENERAL_ACTIVITY_ID:
        return await db.get_all_users()

    ids: list[int] = []
    if raw:
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                ids.append(int(part))
    else:
        ids = [int(activity_id)]

    seen: set[int] = set()
    unique: list = []
    for aid in ids:
        if aid == GENERAL_ACTIVITY_ID:
            return await db.get_all_users()
        subs = await db.get_activity_subscribers(aid)
        for u in subs:
            tid = u.get("telegram_id")
            if tid and int(tid) not in seen:
                seen.add(int(tid))
                unique.append(u)
    return unique


async def _do_broadcast(
    bot,
    activity_id: int,
    source_chat_id: int,
    source_message_id: int,
    admin_chat_id: int,
    target_activity_ids: str | None = None,
):
    """Вспомогательная корутина: делает рассылку и сообщает администратору о результате."""
    recipients = await resolve_broadcast_recipients(activity_id, target_activity_ids=target_activity_ids)

    total = len(recipients)

    status_msg = await bot.send_message(
        chat_id=admin_chat_id,
        text=f"🔄 Запуск рассылки для {total} пользователей..."
    )

    success = 0
    for user in recipients:
        telegram_id = user.get('telegram_id')
        if not telegram_id:
            continue
        try:
            await bot.forward_message(
                chat_id=telegram_id,
                from_chat_id=source_chat_id,
                message_id=source_message_id
            )
            success += 1
            await asyncio.sleep(0.05)  # Защита от Flood Control (макс 20 сообщений/сек)
        except Exception as e:
            logger.warning(f"Broadcast: could not send to {telegram_id}: {e}")

    logger.info(f"Broadcast for activity {activity_id}: {success}/{total} delivered.")
    await status_msg.edit_text(
        LEXICON_RU["msg_broadcast_done"].format(success=success, total=total)
    )


# --- АНОНС АКТИВНОСТИ (в ЛС всем и/или в топик афиши в группе) ---

async def _collect_announce_event_entries(activity_id: int, activity_name: str) -> list[dict]:
    """Собирает ближайшие актуальные события активности для кнопок под анонсом."""
    from app.keyboards import WEEKDAYS_RU
    from app.services.activity_announce import build_announce_event_button_label, MAX_ANNOUNCE_EVENT_BUTTONS

    events = await db.get_events_for_activity(activity_id)
    dated: list[tuple[datetime, dict]] = []
    for ev in events:
        next_run_dt = get_next_run_time(
            ev['event_type'],
            ev.get('event_date'),
            ev.get('weekday'),
            ev.get('event_time'),
            ev.get('last_run'),
            ev.get('end_date'),
            schedule_overrides=ev.get('schedule_overrides'),
        )
        if next_run_dt is not None:
            dated.append((next_run_dt, ev))
    dated.sort(key=lambda pair: pair[0])

    entries: list[dict] = []
    for next_run_dt, ev in dated[:MAX_ANNOUNCE_EVENT_BUTTONS]:
        ev_name = ev.get('name') or activity_name
        wd_label = WEEKDAYS_RU[next_run_dt.weekday()]
        time_str = next_run_dt.strftime("%H:%M")
        entries.append({
            "id": int(ev["id"]),
            "label": build_announce_event_button_label(ev_name, wd_label, time_str),
        })
    return entries


async def _get_digest_thread_id() -> int | None:
    """Возвращает ID топика афиши из настроек (0 -> общий чат без thread_id)."""
    raw = str(await db.get_setting("events_digest_thread_id", "0") or "0").strip()
    try:
        tid = int(raw)
        return tid if tid > 0 else None
    except ValueError:
        return None


def _build_group_post_link(message_id: int) -> str | None:
    raw_gid = str(MAIN_GROUP_ID or "").strip()
    if not raw_gid.startswith("-100"):
        return None
    clean_gid = raw_gid[4:]
    if not clean_gid.isdigit():
        return None
    return f"https://t.me/c/{clean_gid}/{int(message_id)}"


async def _send_announce_preview(target: Message | CallbackQuery, state: FSMContext, activity_id: int, intro_text: str = ""):
    """Показывает живой предпросмотр анонса (с обложкой и кнопками) и панель отправки."""
    from app.services.activity_announce import (
        build_activity_announce_dm_keyboard,
        build_announce_admin_keyboard,
        format_activity_announce_text,
        send_activity_announce_message,
    )
    from app.services.media_cards import can_fit_caption

    activity = await db.get_activity(activity_id)
    if not activity:
        msg = target.message if isinstance(target, CallbackQuery) else target
        if msg:
            await msg.answer(LEXICON_RU["err_activity_not_found"])
        return

    bot = target.bot
    chat_id = target.from_user.id
    event_entries = await _collect_announce_event_entries(activity_id, activity['name'])
    announce_text = format_activity_announce_text(
        activity['name'],
        activity.get('description'),
        intro_text=intro_text,
    )
    photo_id = (activity.get("photo_id") or "").strip() or None
    preview_kb = build_activity_announce_dm_keyboard(
        activity_id,
        event_entries,
        include_subscribe=(activity_id != GENERAL_ACTIVITY_ID),
    )

    await send_activity_announce_message(
        bot,
        chat_id,
        announce_text,
        preview_kb,
        photo_id=photo_id,
    )

    all_users = await db.get_all_users()
    users_count = len(all_users)
    thread_id = await _get_digest_thread_id()
    topic_note = f"топик афиши (ID <code>{thread_id}</code>)" if thread_id else "общий раздел группы (топик афиши не задан)"

    warnings = []
    if photo_id and not can_fit_caption(announce_text):
        plain_len = caption_plain_length(announce_text)
        warnings.append(
            f"⚠️ <i>Текст анонса занимает <b>{plain_len}</b> из {TELEGRAM_CAPTION_LIMIT} симв. — "
            f"из-за лимита Telegram анонс уйдёт без картинки (укоротите подводку или описание, чтобы вернуть фото).</i>"
        )
    warn_block = ("\n\n" + "\n".join(warnings)) if warnings else ""

    panel_text = (
        f"👆 <b>Предпросмотр анонса «{html.escape(activity['name'])}»</b>\n\n"
        f"• Кнопок событий под анонсом: <b>{len(event_entries)}</b>\n"
        f"• В ЛС получат все участники бота: <b>{users_count}</b> чел.\n"
        f"• В группе пост уйдёт в {topic_note} (кнопки откроют бот и подпишут в 1 клик)."
        f"{warn_block}"
    )

    await state.set_state(ActivityAnnounceStates.preview)
    await state.update_data(ann_activity_id=activity_id, ann_intro_text=intro_text)
    panel_kb = build_announce_admin_keyboard(activity_id, users_count, has_intro=bool(intro_text.strip()))
    await bot.send_message(chat_id=chat_id, text=panel_text, reply_markup=panel_kb, parse_mode="HTML")


@router.callback_query(ActivityAction.filter(F.action == "announce"))
async def handle_activity_announce_start(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    """Открывает предпросмотр анонса активности для привлечения участников."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    await state.clear()
    await callback.answer()
    await _send_announce_preview(callback, state, callback_data.activity_id, intro_text="")


@router.callback_query(ActivityAction.filter(F.action == "ann_intro"), ActivityAnnounceStates.preview)
async def handle_activity_announce_ask_intro(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    """Запрашивает короткую подводку перед названием активности."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    await state.set_state(ActivityAnnounceStates.waiting_for_intro)
    await state.update_data(ann_activity_id=callback_data.activity_id)
    await callback.message.edit_text(
        "✏️ <b>Текст подводки к анонсу</b>\n\n"
        "Напишите 1–2 предложения, которые появятся над названием активности "
        "(например: <i>«Запускаем новую утреннюю серию практик — присоединяйтесь!»</i>).\n\n"
        "Или отправьте <code>cancel</code>, чтобы оставить без изменений.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="⬅️ Назад к предпросмотру",
                callback_data=ActivityAction(action="ann_clear_intro", activity_id=callback_data.activity_id).pack(),
            )
        ]]),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(ActivityAnnounceStates.waiting_for_intro)
async def handle_activity_announce_intro_input(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    activity_id = int(data["ann_activity_id"])
    txt = (message.text or "").strip()
    if not txt:
        await message.answer("Отправьте текст подводки обычным сообщением.")
        return
    if txt.lower() == "cancel" or txt.startswith("/"):
        prev_intro = data.get("ann_intro_text", "")
        await _send_announce_preview(message, state, activity_id, intro_text=prev_intro)
        return
    await _send_announce_preview(message, state, activity_id, intro_text=txt)


@router.callback_query(ActivityAction.filter(F.action == "ann_clear_intro"))
async def handle_activity_announce_clear_intro(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    await callback.answer()
    await _send_announce_preview(callback, state, callback_data.activity_id, intro_text="")


async def _publish_announce_to_group(bot, activity: dict, event_entries: list[dict], intro_text: str) -> tuple[bool, str]:
    from app.services.activity_announce import (
        build_activity_announce_group_keyboard,
        format_activity_announce_text,
        send_activity_announce_message,
    )
    bot_info = await bot.get_me()
    bot_username = bot_info.username or ""
    if not bot_username:
        return False, "Не удалось получить @username бота для кнопок."
    announce_text = format_activity_announce_text(activity['name'], activity.get('description'), intro_text=intro_text)
    photo_id = (activity.get("photo_id") or "").strip() or None
    thread_id = await _get_digest_thread_id()
    kb = build_activity_announce_group_keyboard(
        int(activity['id']),
        event_entries,
        bot_username=bot_username,
        include_subscribe=(int(activity['id']) != GENERAL_ACTIVITY_ID),
    )
    sent_msg, with_photo = await send_activity_announce_message(
        bot,
        MAIN_GROUP_ID,
        announce_text,
        kb,
        photo_id=photo_id,
        message_thread_id=thread_id,
    )
    link = _build_group_post_link(sent_msg.message_id)
    photo_note = " с обложкой" if with_photo else ""
    if link:
        return True, f"📢 Опубликовано в группе{photo_note}: <a href=\"{link}\">перейти к посту</a>"
    return True, f"📢 Опубликовано в группе{photo_note}."


async def _send_announce_to_all_dm(bot, activity: dict, event_entries: list[dict], intro_text: str) -> tuple[int, int]:
    from app.services.activity_announce import (
        build_activity_announce_dm_keyboard,
        format_activity_announce_text,
        send_activity_announce_message,
    )
    activity_id = int(activity['id'])
    announce_text = format_activity_announce_text(activity['name'], activity.get('description'), intro_text=intro_text)
    photo_id = (activity.get("photo_id") or "").strip() or None
    recipients = await db.get_all_users()
    sub_ids: set[int] = set()
    if activity_id != GENERAL_ACTIVITY_ID:
        subs = await db.get_activity_subscribers(activity_id)
        sub_ids = {int(s['telegram_id']) for s in subs if s.get('telegram_id')}

    kb_unsub = build_activity_announce_dm_keyboard(
        activity_id,
        event_entries,
        include_subscribe=(activity_id != GENERAL_ACTIVITY_ID),
    )
    kb_sub = build_activity_announce_dm_keyboard(
        activity_id,
        event_entries,
        include_subscribe=False,
    )

    total = len(recipients)
    success = 0
    for user in recipients:
        uid = user.get('telegram_id')
        if not uid:
            continue
        uid_int = int(uid)
        kb = kb_sub if uid_int in sub_ids else kb_unsub
        try:
            await send_activity_announce_message(bot, uid_int, announce_text, kb, photo_id=photo_id)
            success += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            logger.warning(f"Activity announce DM failed for {uid_int}: {e}")
    return success, total


@router.callback_query(ActivityAction.filter(F.action.in_({"ann_dm_all", "ann_grp", "ann_both"})), ActivityAnnounceStates.preview)
async def handle_activity_announce_send(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    """Отправляет анонс в группу, в ЛС всем или сразу туда и туда."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    data = await state.get_data()
    activity_id = int(data.get("ann_activity_id") or callback_data.activity_id)
    intro_text = data.get("ann_intro_text", "") or ""
    await state.clear()

    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    action = callback_data.action
    await callback.answer("Отправляю анонс…")
    try:
        await callback.message.edit_text("🔄 <b>Отправка анонса…</b>", parse_mode="HTML")
    except Exception:
        pass

    event_entries = await _collect_announce_event_entries(activity_id, activity['name'])
    lines = [f"✅ <b>Анонс «{html.escape(activity['name'])}» завершён</b>"]

    if action in ("ann_grp", "ann_both"):
        try:
            ok, msg = await _publish_announce_to_group(callback.bot, activity, event_entries, intro_text)
            lines.append(msg if ok else f"⚠️ Группа: {msg}")
        except Exception as e:
            logger.error(f"Activity announce to group failed for {activity_id}: {e}", exc_info=True)
            lines.append(f"⚠️ Не удалось отправить в группу: {html.escape(str(e)[:120])}")

    if action in ("ann_dm_all", "ann_both"):
        success, total = await _send_announce_to_all_dm(callback.bot, activity, event_entries, intro_text)
        lines.append(f"👥 В ЛС доставлено: <b>{success} из {total}</b>")

    await callback.message.edit_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
    await _send_activity_details_message(callback.message, activity_id, user_id_override=callback.from_user.id)


@router.callback_query(ActivityAction.filter(F.action == "ann_cancel"))
async def handle_activity_announce_cancel(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    await state.clear()
    await callback.answer("Анонс отменён")
    await _send_activity_details_message(callback, callback_data.activity_id)


@router.callback_query(ActivityAction.filter(F.action == "broadcast"))
async def handle_broadcast_start(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    """Начинает FSM-диалог рассылки от имени администратора."""
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return

    activity_id = callback_data.activity_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return

    # Для общей активности считаем всех пользователей, иначе — подписчиков
    if activity_id == GENERAL_ACTIVITY_ID:
        recipients = await db.get_all_users()
    else:
        recipients = await db.get_activity_subscribers(activity_id)
    count = len(recipients)

    if count == 0:
        await callback.answer(
            LEXICON_RU["msg_broadcast_no_subscribers"].format(activity_name=activity['name']),
            show_alert=True
        )
        return

    await state.set_state(BroadcastStates.waiting_for_message)
    await state.update_data(activity_id=activity_id, activity_name=activity['name'], subscriber_count=count)

    await callback.message.answer(
        LEXICON_RU["msg_broadcast_ask_message"].format(
            activity_name=activity['name'],
            count=count
        ),
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(BroadcastStates.waiting_for_message)
async def handle_broadcast_message(message: Message, state: FSMContext):
    """Получает сообщение для рассылки и предлагает выбрать время отправки."""
    data = await state.get_data()
    activity_id = data['activity_id']
    activity_name = data['activity_name']
    count = data['subscriber_count']

    await state.update_data(
        source_chat_id=message.chat.id,
        source_message_id=message.message_id
    )
    await state.set_state(BroadcastStates.waiting_for_schedule)

    keyboard = get_broadcast_schedule_keyboard(activity_id)
    await message.answer(
        LEXICON_RU["msg_broadcast_preview"].format(activity_name=activity_name, count=count)
        + "\n\n" + LEXICON_RU["msg_broadcast_ask_schedule"],
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@router.callback_query(ActivityAction.filter(F.action == "broadcast_now"), BroadcastStates.waiting_for_schedule)
async def handle_broadcast_now(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    """Немедленно выполняет рассылку."""
    data = await state.get_data()
    activity_id = data['activity_id']
    target_activity_ids = data.get('target_activity_ids')
    source_chat_id = data['source_chat_id']
    source_message_id = data['source_message_id']
    admin_chat_id = callback.message.chat.id

    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer()

    await _do_broadcast(
        callback.bot,
        activity_id,
        source_chat_id,
        source_message_id,
        admin_chat_id,
        target_activity_ids=target_activity_ids,
    )


@router.message(BroadcastStates.waiting_for_schedule)
async def handle_broadcast_schedule_input(message: Message, state: FSMContext, scheduler=None):
    """Получает дату/время для отложенной рассылки и планирует задачу."""
    from zoneinfo import ZoneInfo
    MOSCOW_TZ = ZoneInfo("Europe/Moscow")
    now = datetime.now(MOSCOW_TZ)

    try:
        run_dt = datetime.strptime(message.text.strip(), "%d.%m.%Y %H:%M").replace(tzinfo=MOSCOW_TZ)
    except ValueError:
        await message.reply(LEXICON_RU["err_broadcast_invalid_datetime"], parse_mode="HTML")
        return

    if run_dt <= now:
        await message.reply(LEXICON_RU["err_broadcast_past_datetime"])
        return

    data = await state.get_data()
    activity_id = data['activity_id']
    target_activity_ids = data.get('target_activity_ids')
    source_chat_id = data['source_chat_id']
    source_message_id = data['source_message_id']
    admin_chat_id = message.chat.id

    await state.clear()

    broadcast_id = await db.create_scheduled_broadcast(
        activity_id=activity_id,
        source_chat_id=source_chat_id,
        source_message_id=source_message_id,
        admin_chat_id=admin_chat_id,
        scheduled_at=run_dt,
        target_activity_ids=target_activity_ids,
    )
    job_id = f"broadcast_{broadcast_id}"
    dt_str = run_dt.strftime("%d.%m.%Y в %H:%M")
    logger.info(f"Broadcast saved to DB with id={broadcast_id} ({job_id}) for {dt_str}")
    await message.answer(
        LEXICON_RU["msg_broadcast_scheduled"].format(dt_str=dt_str, job_id=job_id),
        parse_mode="HTML"
    )


@router.callback_query(ActivityAction.filter(F.action == "broadcast_cancel"))
async def handle_broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    """Отменяет рассылку из любого состояния FSM."""
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(LEXICON_RU["msg_broadcast_cancelled"])
    await callback.answer()

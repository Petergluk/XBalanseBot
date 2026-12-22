# XBalanseBot/app/handlers/event_handlers.py
# FULL FILE EMITTED: YES
# v2.4.0
# 2025-08-29 04:15:00
"""
Модуль для управления событиями.

Версия 2.4.0:
- Полностью переведена логика обработки callback_data на использование фабрик
  из `app.callbacks`, что повышает надежность и читаемость кода.
- Удалены устаревшие методы парсинга callback_data на основе строк.

Версия 2.3.0:
- УЛУЧШЕНИЕ (UX): Полностью переработан FSM-диалог создания события.
- Добавлен шаг предпросмотра и подтверждения перед сохранением.
- Текстовые команды ('.', 'нет') заменены на инлайн-кнопки.
- При запросе описания и напоминания теперь показываются значения по умолчанию.
- Реализована автоматическая очистка сообщений диалога после успешного создания.
- Внесены исправления в FSM для корректного редактирования и удаления сообщений.
- Исправлена ошибка TypeError при обработке callback-данных `create_event_for_`.
"""
import logging
from datetime import datetime, timedelta, time, date
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest

from app.database import db
from app.keyboards import (
    get_events_keyboard, get_event_details_keyboard, confirm_delete_keyboard,
    get_activities_keyboard_for_event, get_event_edit_keyboard, get_weekday_keyboard,
    get_use_default_keyboard, get_event_creation_confirmation_keyboard,
    get_cancel_dialog_keyboard, get_back_to_menu_keyboard,
    get_schedule_overrides_list_keyboard, get_schedule_override_item_keyboard
)
from app.states import EventCreationStates, EventEditStates
from app.services.media_cards import (
    TELEGRAM_CAPTION_LIMIT,
    CAPTION_SAFE_LIMIT,
    caption_overflow_warning,
    caption_plain_length,
    effective_event_photo_id,
    safe_edit_or_replace_text,
)
from app.utils import (is_admin, format_amount, get_next_run_time, format_weekdays, get_recurring_occurrence_entries, parse_reschedule_time, parse_reschedule_datetime, normalize_schedule_overrides, WEEKDAYS_SHORT_RU)
from app.config import CURRENCY_SYMBOL, SYSTEM_FUND_USER_ID
from app.lexicon import LEXICON_RU
from app.services.scheduler_jobs import schedule_event_jobs, remove_event_jobs
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.callbacks import (
    GeneralAction, ActivityAction, EventAction, EventEditAction, EventCreationAction,
    EventScheduleOverrideAction, ConfirmDeleteAction, GraceCreditAction
)
import html
from psycopg.rows import dict_row

router = Router()
logger = logging.getLogger(__name__)

MOSCOW_TZ = ZoneInfo("Europe/Moscow")
MSK_LABEL = "MSK"

REMINDER_VARIABLES_HELP_TEXT = LEXICON_RU["msg_event_reminder_vars_help"]

# --- HELPERS ---

async def cleanup_creation_dialog(bot: Bot, chat_id: int, state: FSMContext):
    """Удаляет все сообщения, связанные с диалогом создания события."""
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    if message_ids:
        try:
            # Удаляем все сообщения, кроме самого последнего (которое может быть уже удалено)
            # В случае ошибки edit_text, последнее сообщение может остаться
            await bot.delete_messages(chat_id=chat_id, message_ids=message_ids[:-1])
        except Exception as e:
            logger.warning(f"Could not delete messages in creation dialog cleanup: {e}")
    await state.clear()


from app.utils import add_message_id_to_state


# --- USER COMMANDS ---

@router.message(Command("event", ignore_case=True), F.chat.type == "private")
async def cmd_event(target: Message | CallbackQuery):
    events = await db.get_all_events()
    if not events:
        from app.keyboards import get_back_to_menu_keyboard
        text = LEXICON_RU["msg_events_none_soon"]
        if isinstance(target, Message):
            await target.answer(text, reply_markup=get_back_to_menu_keyboard())
        elif isinstance(target, CallbackQuery):
            await safe_edit_or_replace_text(target, text, reply_markup=get_back_to_menu_keyboard(), parse_mode="HTML")
        return

    now = datetime.now(MOSCOW_TZ)
    week_ahead = now + timedelta(days=7)

    dated_events = []
    for event in events:
        next_run = get_next_run_time(
            event['event_type'],
            event.get('event_date'),
            event.get('weekday'),
            event.get('event_time'),
            event.get('last_run'),
            event.get('end_date'),
            schedule_overrides=event.get('schedule_overrides'),
        )
        if next_run:
            dated_events.append((next_run, event))

    dated_events.sort(key=lambda x: x[0]) # Сортируем по дате
    this_week_events = [event for run_time, event in dated_events if run_time <= week_ahead]

    if not this_week_events:
        from app.keyboards import get_back_to_menu_keyboard
        text = LEXICON_RU["msg_events_none_this_week"]
        if isinstance(target, Message):
            await target.answer(text, reply_markup=get_back_to_menu_keyboard())
        elif isinstance(target, CallbackQuery):
            await safe_edit_or_replace_text(target, text, reply_markup=get_back_to_menu_keyboard(), parse_mode="HTML")
        return

    keyboard = await get_events_keyboard(this_week_events)
    text = LEXICON_RU["msg_events_this_week_header"]
    if isinstance(target, Message):
        await target.answer(text, reply_markup=keyboard)
    elif isinstance(target, CallbackQuery):
        await safe_edit_or_replace_text(target, text, reply_markup=keyboard, parse_mode="HTML")

@router.callback_query(EventAction.filter(F.action == "view"))
async def process_event_selection(callback: CallbackQuery, callback_data: EventAction):
    """Показывает полноценную интерактивную карточку события (с записью/отменой и кнопками админа)."""
    from app.handlers.activity_handlers import _view_event_from_activity
    await _view_event_from_activity(callback, callback_data)

@router.callback_query(GeneralAction.filter(F.action == "back_to_events"))
async def back_to_events_list(callback: CallbackQuery):
    await cmd_event(callback)
    await callback.answer()

# --- ADMIN: CREATE EVENT (REWORKED FSM) ---

@router.message(Command("create_event", ignore_case=True), F.chat.type == "private")
async def cmd_create_event(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await message.reply(LEXICON_RU["err_no_admin_rights"])
        return

    activities = await db.get_all_activities()
    keyboard = await get_activities_keyboard_for_event(activities)
    await state.set_state(EventCreationStates.waiting_for_activity)
    sent_msg = await message.answer(LEXICON_RU["msg_event_ask_activity"], reply_markup=keyboard)
    await state.update_data(message_ids=[message.message_id, sent_msg.message_id])


@router.callback_query(EventCreationAction.filter(F.action == "select_activity"))
async def start_event_creation_from_activity(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction = None):
    if not await is_admin(callback.from_user.id):
        await callback.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return

    # If called from activity directly, activity_id might be in state already
    # or we can extract it if callback_data is provided
    if callback_data:
        activity_id = callback_data.activity_id
        await state.update_data(activity_id=activity_id)
    else:
        data = await state.get_data()
        activity_id = data.get('activity_id')
    await state.set_state(EventCreationStates.waiting_for_event_name)

    data = await state.get_data()
    message_ids = data.get('message_ids', [callback.message.message_id])

    await safe_edit_or_replace_text(
        callback,
        LEXICON_RU["msg_event_ask_name"],
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    await state.update_data(message_ids=message_ids)
    await callback.answer()


@router.message(EventCreationStates.waiting_for_event_name)
async def process_event_name(message: Message, state: FSMContext):
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    message_ids.append(message.message_id)

    name = message.text
    if name.strip() == '.': name = None
    await state.update_data(name=name)
    await state.set_state(EventCreationStates.waiting_for_event_description)

    activity = await db.get_activity(data['activity_id'])

    prompt_text = LEXICON_RU["msg_event_ask_description"].format(activity_desc=activity['description'] or LEXICON_RU["msg_activity_no_description"])
    keyboard = get_use_default_keyboard(
        LEXICON_RU["btn_use_activity_desc"],
        EventCreationAction(action="use_activity_desc").pack()
    )

    sent_message = await message.answer(
        prompt_text,
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    message_ids.append(sent_message.message_id)
    await state.update_data(message_ids=message_ids)

@router.callback_query(EventCreationAction.filter(F.action == "use_activity_desc"), EventCreationStates.waiting_for_event_description)
async def process_use_activity_description(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    await state.update_data(description=None)
    await state.set_state(EventCreationStates.waiting_for_type)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Разовое", callback_data=EventCreationAction(action="set_type", event_type="single").pack())],
        [InlineKeyboardButton(text="Регулярное", callback_data=EventCreationAction(action="set_type", event_type="recurring").pack())]
    ])
    await callback.message.edit_text(LEXICON_RU["msg_event_ask_type"], reply_markup=keyboard)
    await callback.answer()

@router.message(EventCreationStates.waiting_for_event_description)
async def process_event_description(message: Message, state: FSMContext):
    data = await state.get_data()

    if len(message.text) > 4000:
        await message.reply("Описание слишком длинное (макс. 4000 символов). Пожалуйста, сократите текст.")
        return

    message_ids = add_message_id_to_state(data, message.message_id)

    await state.update_data(description=message.text)
    await state.set_state(EventCreationStates.waiting_for_type)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=LEXICON_RU["btn_event_type_single"], callback_data=EventCreationAction(action="set_type", event_type="single").pack())],
        [InlineKeyboardButton(text=LEXICON_RU["btn_event_type_recurring"], callback_data=EventCreationAction(action="set_type", event_type="recurring").pack())]
    ])

    sent_message = await message.answer(
        LEXICON_RU["msg_event_ask_type"],
        reply_markup=keyboard
    )
    message_ids.append(sent_message.message_id)
    await state.update_data(message_ids=message_ids)

@router.callback_query(EventCreationAction.filter(F.action == "set_type"), EventCreationStates.waiting_for_type)
async def process_event_type(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    event_type = callback_data.event_type
    await state.update_data(event_type=event_type)

    if event_type == "single":
        await state.set_state(EventCreationStates.waiting_for_date)
        await callback.message.edit_text(
            LEXICON_RU["msg_event_ask_date_single"],
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML"
        )
    else:
        await state.update_data(weekdays=[])
        await state.set_state(EventCreationStates.waiting_for_weekday)
        keyboard = get_weekday_keyboard(selected_weekdays=[])
        await callback.message.edit_text(
            LEXICON_RU["msg_event_ask_weekdays"],
            reply_markup=keyboard
        )
    await callback.answer()

async def proceed_to_cost_from_date(message: Message, state: FSMContext):
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    message_ids.append(message.message_id)

    await state.update_data(message_ids=message_ids)
    await state.set_state(EventCreationStates.waiting_for_cost)

    if data.get('activity_id') == 1:
        prompt_text = LEXICON_RU["msg_event_ask_cost"]
    else:
        prompt_text = LEXICON_RU["msg_event_ask_sub_cost"].format(currency_symbol=CURRENCY_SYMBOL)

    sent_message = await message.answer(
        prompt_text,
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    message_ids.append(sent_message.message_id)
    await state.update_data(message_ids=message_ids)

@router.message(EventCreationStates.waiting_for_date)
async def process_event_date(message: Message, state: FSMContext):
    date_text = message.text.replace(',', '.')
    try:
        naive = datetime.strptime(date_text, "%d.%m.%Y %H:%M")
        event_date = naive.replace(tzinfo=MOSCOW_TZ)

        if event_date < datetime.now(MOSCOW_TZ):
            await message.reply(LEXICON_RU["err_event_date_past"])
            return

        await state.update_data(event_date=event_date.isoformat(), weekday=None, event_time=None)
        await proceed_to_cost_from_date(message, state)
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_date_format"], parse_mode="HTML")

@router.callback_query(EventCreationAction.filter(F.action == "toggle_weekday"), EventCreationStates.waiting_for_weekday)
async def process_event_weekday_toggle(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    data = await state.get_data()
    selected = set(data.get('weekdays', []))
    weekday = callback_data.weekday
    if weekday in selected:
        selected.remove(weekday)
    else:
        selected.add(weekday)
    selected_list = sorted(list(selected))
    await state.update_data(weekdays=selected_list)
    keyboard = get_weekday_keyboard(selected_weekdays=selected_list)
    await callback.message.edit_reply_markup(reply_markup=keyboard)
    await callback.answer()

@router.callback_query(EventCreationAction.filter(F.action == "confirm_weekdays"), EventCreationStates.waiting_for_weekday)
async def process_event_weekday_confirm(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected = data.get('weekdays', [])
    if not selected:
        await callback.answer(LEXICON_RU["err_event_no_weekdays_selected"], show_alert=True)
        return
    weekday_str = ",".join(map(str, sorted(selected)))
    await state.update_data(weekday=weekday_str)
    await state.set_state(EventCreationStates.waiting_for_time)
    await callback.message.edit_text(
        LEXICON_RU["msg_event_ask_time_recurring"].format(weekdays=format_weekdays(weekday_str)),
        parse_mode="HTML"
    )
    await callback.answer()

# Fix 1: Allow typing time directly in weekday state (auto-confirm selected days)
@router.message(EventCreationStates.waiting_for_weekday)
async def process_time_in_weekday_state(message: Message, state: FSMContext):
    """Handles time input directly in weekday state - auto-confirm selected days first."""
    data = await state.get_data()
    selected = data.get('weekdays', [])
    if not selected:
        await message.reply(LEXICON_RU["err_event_no_weekdays_selected"])
        return
    try:
        event_time = datetime.strptime(message.text.strip(), "%H:%M").time()
        weekday_str = ",".join(map(str, sorted(selected)))
        await state.update_data(weekday=weekday_str, event_time=event_time.isoformat(), event_date=None)
        await state.set_state(EventCreationStates.waiting_for_end_date)
        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from aiogram.utils.keyboard import InlineKeyboardBuilder
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(
            text=LEXICON_RU["btn_event_no_end_date"],
            callback_data=EventCreationAction(action="no_end_date").pack()
        ))
        builder.row(InlineKeyboardButton(
            text=LEXICON_RU["btn_cancel"],
            callback_data=GeneralAction(action="cancel_dialog").pack()
        ))
        await message.answer(
            LEXICON_RU["msg_event_ask_end_date"].format(
                weekdays=format_weekdays(weekday_str),
                time_str=event_time.strftime("%H:%M")
            ),
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_time_format"], parse_mode="HTML")

@router.message(EventCreationStates.waiting_for_time)
async def process_event_time(message: Message, state: FSMContext):
    try:
        event_time = datetime.strptime(message.text.strip(), "%H:%M").time()
        await state.update_data(event_time=event_time.isoformat(), event_date=None)
        # After time, ask for end_date
        data = await state.get_data()
        await state.set_state(EventCreationStates.waiting_for_end_date)
        from aiogram.utils.keyboard import InlineKeyboardBuilder
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(
            text=LEXICON_RU["btn_event_no_end_date"],
            callback_data=EventCreationAction(action="no_end_date").pack()
        ))
        builder.row(InlineKeyboardButton(
            text=LEXICON_RU["btn_cancel"],
            callback_data=GeneralAction(action="cancel_dialog").pack()
        ))
        await message.answer(
            LEXICON_RU["msg_event_ask_end_date"].format(
                weekdays=format_weekdays(data.get('weekday', '')),
                time_str=event_time.strftime("%H:%M")
            ),
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_time_format"], parse_mode="HTML")

@router.callback_query(EventCreationAction.filter(F.action == "no_end_date"), EventCreationStates.waiting_for_end_date)
async def process_event_no_end_date(callback: CallbackQuery, state: FSMContext):
    await state.update_data(end_date=None)
    await callback.message.edit_reply_markup(reply_markup=None)
    await proceed_to_cost_from_date(callback.message, state)
    await callback.answer()

@router.message(EventCreationStates.waiting_for_end_date)
async def process_event_end_date(message: Message, state: FSMContext):
    try:
        end_date = datetime.strptime(message.text.strip(), "%d.%m.%Y").date()
        await state.update_data(end_date=end_date.isoformat())
        await proceed_to_cost_from_date(message, state)
    except ValueError:
        await message.reply("\u274c Неверный формат. Введите дату в формате <b>ДД.ММ.ГГГГ</b>.", parse_mode="HTML")


@router.message(EventCreationStates.waiting_for_cost)
async def process_event_cost(message: Message, state: FSMContext):
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    message_ids.append(message.message_id)

    try:
        cost = Decimal(message.text.replace(',', '.'))
        if cost < 0: raise ValueError()
        await state.update_data(cost=str(cost))
        if data.get('activity_id') == 1:
            await state.update_data(allow_manual_registration=False, single_cost=None)
            await state.set_state(EventCreationStates.waiting_for_link)
            sent_message = await message.answer(
                LEXICON_RU["msg_event_ask_link"],
                reply_markup=get_cancel_dialog_keyboard(),
                parse_mode="HTML"
            )
        else:
            from app.keyboards import get_event_access_mode_keyboard
            await state.set_state(EventCreationStates.waiting_for_access_mode)
            sent_message = await message.answer(
                LEXICON_RU["msg_event_ask_access_mode"],
                reply_markup=get_event_access_mode_keyboard(),
                parse_mode="HTML"
            )
        message_ids.append(sent_message.message_id)
        await state.update_data(message_ids=message_ids)

    except (InvalidOperation, ValueError):
        await message.reply(LEXICON_RU["err_event_invalid_cost"])


@router.callback_query(EventCreationAction.filter(F.action == "set_access"), EventCreationStates.waiting_for_access_mode)
async def process_event_access_mode(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    data = await state.get_data()
    allow_single = bool(callback_data.allow_single)
    if allow_single:
        await state.update_data(allow_manual_registration=True)
        await state.set_state(EventCreationStates.waiting_for_single_cost)
        sub_cost_str = format_amount(Decimal(str(data.get('cost', '0'))))
        await callback.message.edit_text(
            LEXICON_RU["msg_event_ask_single_cost"].format(
                sub_cost=sub_cost_str,
                currency_symbol=CURRENCY_SYMBOL
            ),
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML"
        )
    else:
        await state.update_data(allow_manual_registration=False, single_cost=None)
        await state.set_state(EventCreationStates.waiting_for_link)
        await callback.message.edit_text(
            LEXICON_RU["msg_event_ask_link"],
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML"
        )
    await callback.answer()


@router.message(EventCreationStates.waiting_for_single_cost)
async def process_event_single_cost(message: Message, state: FSMContext):
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    message_ids.append(message.message_id)

    try:
        raw_text = message.text.strip()
        if raw_text == '.':
            single_cost = Decimal(str(data.get('cost', '0')))
        else:
            single_cost = Decimal(raw_text.replace(',', '.'))
            if single_cost < 0:
                raise ValueError()
        await state.update_data(single_cost=str(single_cost))
        await state.set_state(EventCreationStates.waiting_for_link)
        sent_message = await message.answer(
            LEXICON_RU["msg_event_ask_link"],
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML"
        )
        message_ids.append(sent_message.message_id)
        await state.update_data(message_ids=message_ids)

    except (InvalidOperation, ValueError):
        await message.reply(LEXICON_RU["err_event_invalid_cost"])


def get_reminder_time_presets_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура быстрого выбора времени 1-го (предварительного) напоминания + кнопка Отмена."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⏱ 15 мин", callback_data="rem_preset_15"),
            InlineKeyboardButton(text="⏱ 20 мин", callback_data="rem_preset_20"),
            InlineKeyboardButton(text="⏱ 30 мин", callback_data="rem_preset_30"),
            InlineKeyboardButton(text="⏱ 60 мин", callback_data="rem_preset_60"),
        ],
        [
            InlineKeyboardButton(text="🚀 Только на старте (0 мин)", callback_data="rem_preset_0"),
        ],
        [
            InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()),
        ],
    ])


@router.message(EventCreationStates.waiting_for_link)
async def process_event_link(message: Message, state: FSMContext):
    data = await state.get_data()

    link = message.text.strip()
    from urllib.parse import urlparse
    parsed = urlparse(link)
    if not (parsed.scheme in ('http', 'https') and parsed.netloc):
        await message.reply("Некорректная ссылка (нет http/https или домена).")
        return

    message_ids = add_message_id_to_state(data, message.message_id)

    await state.update_data(link=link)
    await state.set_state(EventCreationStates.waiting_for_reminder_time)

    sent_message = await message.answer(
        LEXICON_RU["msg_event_ask_reminder_time"],
        reply_markup=get_reminder_time_presets_keyboard(),
        parse_mode="HTML"
    )
    message_ids.append(sent_message.message_id)
    await state.update_data(message_ids=message_ids)


async def _build_live_reminder_preview(data: dict, reminder_time: int, template_str: str) -> str:
    """Формирует живой предпросмотр текста напоминания с подставленными переменными текущего события."""
    activity = await db.get_activity(data.get('activity_id')) if data.get('activity_id') else None
    event_name = data.get('name') or (activity['name'] if activity else "Событие")
    event_description = data.get('description') or (activity['description'] if activity else "")

    next_run_dt = None
    try:
        if data.get('event_type') == 'single' and data.get('event_date'):
            ed = data['event_date']
            next_run_dt = datetime.fromisoformat(ed) if isinstance(ed, str) else ed
        elif data.get('event_time'):
            et = time.fromisoformat(data['event_time']) if isinstance(data['event_time'], str) else data['event_time']
            raw_end = data.get('end_date')
            end_d = datetime.strptime(raw_end, "%Y-%m-%d").date() if isinstance(raw_end, str) else raw_end
            next_run_dt = get_next_run_time('recurring', None, data.get('weekday'), et, None, end_d)
    except Exception:
        next_run_dt = None

    start_date = next_run_dt.strftime('%d.%m.%Y') if next_run_dt else 'ДД.ММ.ГГГГ'
    start_time = next_run_dt.strftime('%H:%M') if next_run_dt else 'ЧЧ:ММ'

    try:
        cost_val = Decimal(str(data.get('cost', '0')))
    except Exception:
        cost_val = Decimal('0')
    cost_str = format_amount(cost_val) if cost_val > 0 else "Бесплатно"
    curr_str = CURRENCY_SYMBOL if cost_val > 0 else ""

    from app.utils import safe_format_template
    return safe_format_template(
        template_str,
        event_name=html.escape(str(event_name)),
        event_description=html.escape(str(event_description)),
        start_date=start_date,
        start_time=start_time,
        cost=cost_str,
        currency_symbol=curr_str,
        reminder_minutes=reminder_time,
        link=html.escape(str(data.get('link') or "—")),
    )


@router.callback_query(F.data.startswith("rem_preset_"), EventCreationStates.waiting_for_reminder_time)
async def process_event_reminder_time_preset(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    reminder_time = int(callback.data.replace("rem_preset_", ""))
    data = await state.get_data()
    await state.update_data(reminder_time=reminder_time)
    if reminder_time > 0:
        await state.set_state(EventCreationStates.waiting_for_reminder_text)
        default_reminder = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])
        rendered_preview = await _build_live_reminder_preview(data, reminder_time, default_reminder)
        prompt_text = LEXICON_RU["msg_event_ask_reminder_text"].format(
            rendered_preview=rendered_preview,
            default_reminder=html.escape(default_reminder),
            vars_help=REMINDER_VARIABLES_HELP_TEXT
        )
        keyboard = get_use_default_keyboard(
            LEXICON_RU["btn_use_default_reminder"],
            EventCreationAction(action="use_default_reminder").pack()
        )
        await callback.message.edit_text(prompt_text, reply_markup=keyboard, parse_mode="HTML")
    else:
        await state.update_data(reminder_text=None)
        await show_event_preview(callback, state)


@router.message(EventCreationStates.waiting_for_reminder_time)
async def process_event_reminder_time(message: Message, state: FSMContext):
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    message_ids.append(message.message_id)

    try:
        reminder_time = int(message.text)
        if reminder_time < 0: raise ValueError()
        await state.update_data(reminder_time=reminder_time)

        if reminder_time > 0:
            await state.set_state(EventCreationStates.waiting_for_reminder_text)
            default_reminder = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])
            rendered_preview = await _build_live_reminder_preview(data, reminder_time, default_reminder)

            prompt_text = LEXICON_RU["msg_event_ask_reminder_text"].format(
                rendered_preview=rendered_preview,
                default_reminder=html.escape(default_reminder),
                vars_help=REMINDER_VARIABLES_HELP_TEXT
            )
            keyboard = get_use_default_keyboard(
                LEXICON_RU["btn_use_default_reminder"],
                EventCreationAction(action="use_default_reminder").pack()
            )
            sent_message = await message.answer(prompt_text, reply_markup=keyboard, parse_mode="HTML")
            message_ids.append(sent_message.message_id)
            await state.update_data(message_ids=message_ids)

        else:
            await state.update_data(reminder_text=None)
            await show_event_preview(message, state)

    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_reminder_time"])
        message_ids.append(message.message_id)
        await state.update_data(message_ids=message_ids)

@router.callback_query(EventCreationAction.filter(F.action == "use_default_reminder"), EventCreationStates.waiting_for_reminder_text)
async def process_use_default_reminder(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    await state.update_data(reminder_text=None)
    await show_event_preview(callback, state)


@router.message(EventCreationStates.waiting_for_reminder_text)
async def process_event_reminder_text(message: Message, state: FSMContext):
    await state.update_data(reminder_text=message.text)
    await show_event_preview(message, state)

async def show_event_preview(target: Message | CallbackQuery, state: FSMContext):
    data = await state.get_data()
    message_ids = list(data.get('message_ids', []))

    activity = await db.get_activity(data['activity_id'])

    name = data.get('name') or activity['name']
    description = data.get('description') or activity['description']

    schedule_str = LEXICON_RU["msg_event_schedule_not_determined"]
    if data['event_type'] == 'single':
        parsed_date = datetime.fromisoformat(data['event_date'])
        schedule_str = LEXICON_RU["msg_event_preview_schedule_single"].format(date_str=parsed_date.strftime('%d.%m.%Y в %H:%M'), msk_label=MSK_LABEL)
    else:
        parsed_time = time.fromisoformat(data['event_time'])
        end_date_str = None
        if data.get('end_date'):
            from datetime import date as date_type
            end_date_str = date_type.fromisoformat(data['end_date']).strftime('%d.%m.%Y')
        end_date_label = LEXICON_RU["msg_event_end_date_label"].format(end_date=end_date_str) if end_date_str else LEXICON_RU["msg_event_no_end_date_label"]
        schedule_str = LEXICON_RU["msg_event_preview_schedule_recurring"].format(weekdays=format_weekdays(data['weekday']), time_str=parsed_time.strftime('%H:%M'), msk_label=MSK_LABEL) + f" ({end_date_label})"

    sub_cost_fmt = format_amount(Decimal(str(data['cost'])))
    if data.get('allow_manual_registration'):
        raw_single = data.get('single_cost')
        single_fmt = format_amount(Decimal(str(raw_single))) if raw_single is not None else sub_cost_fmt
        cost = f"{sub_cost_fmt} {CURRENCY_SYMBOL} (по подписке) | 🎟 Разово без подписки: {single_fmt}"
    elif data.get('activity_id') != 1:
        cost = f"{sub_cost_fmt} (🔒 только по подписке)"
    else:
        cost = sub_cost_fmt
    reminder = f"{data['reminder_time']} мин." if data['reminder_time'] > 0 else LEXICON_RU["msg_event_no_reminder"]

    escaped_desc = html.escape((description or "").strip())
    description_block = f"\n\n{escaped_desc}" if escaped_desc else ""
    preview_text = LEXICON_RU["msg_event_preview_details"].format(
        name=html.escape(name or ""),
        activity_name=html.escape(activity['name'] or ""),
        description_block=description_block,
        schedule_str=schedule_str,
        cost=cost,
        currency_symbol=CURRENCY_SYMBOL,
        link=html.escape(data['link'] or ""),
        reminder=reminder
    )

    await state.set_state(EventCreationStates.waiting_for_confirmation)
    keyboard = get_event_creation_confirmation_keyboard()
    if isinstance(target, Message):
        message_ids.append(target.message_id)
        sent = await target.answer(preview_text, reply_markup=keyboard, parse_mode="HTML")
        message_ids.append(sent.message_id)
    else:
        await target.message.edit_text(preview_text, reply_markup=keyboard, parse_mode="HTML")
        await target.answer()
    await state.update_data(message_ids=message_ids)

@router.callback_query(EventCreationAction.filter(F.action == "confirm_create"), EventCreationStates.waiting_for_confirmation)
async def confirm_event_creation(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction, scheduler: AsyncIOScheduler):
    """
    Обрабатывает финальное подтверждение и создает событие.
    """
    await create_event_from_state(callback, state, scheduler)

async def create_event_from_state(target: CallbackQuery, state: FSMContext, scheduler: AsyncIOScheduler):
    try:
        await target.answer("✅ Сохраняю событие...")
    except Exception:
        pass
    data = await state.get_data()
    bot = target.bot
    chat_id = target.message.chat.id
    from_user_id = target.from_user.id

    await cleanup_creation_dialog(bot, chat_id, state)

    event_data = {
        'activity_id': data.get('activity_id'),
        'name': data.get('name'),
        'description': data.get('description'),
        'event_type': data['event_type'],
        'cost': data['cost'],
        'allow_manual_registration': bool(data.get('allow_manual_registration', False)),
        'single_cost': data.get('single_cost'),
        'link': data['link'],
        'reminder_time': data['reminder_time'],
        'reminder_text': data.get('reminder_text'),
        'created_by': from_user_id,
        'event_date': datetime.fromisoformat(data['event_date']) if data.get('event_date') else None,
        'weekday': data.get('weekday'),
        'event_time': time.fromisoformat(data['event_time']) if data.get('event_time') else None,
        'end_date': __import__('datetime').date.fromisoformat(data['end_date']) if data.get('end_date') else None,
    }

    event_id = await db.create_event(**event_data)
    event_details = await db.get_event(event_id)
    if event_details:
        await schedule_event_jobs(event_details, bot, scheduler)

    logger.info(f"Admin {from_user_id} created new event {event_id}.")
    await bot.send_message(chat_id, LEXICON_RU["msg_event_created_success"].format(event_id=event_id))


# --- ADMIN: INLINE EDIT/DELETE FLOW ---

async def _get_event_edit_kb(event_id: int) -> InlineKeyboardMarkup:
    ev = await db.get_event(event_id)
    return await get_event_edit_keyboard(
        event_id,
        is_recurring=bool(ev and ev.get('event_type') == 'recurring'),
        has_own_photo=bool(ev and ev.get('photo_id')),
    )

@router.callback_query(EventAction.filter(F.action == "edit_menu"))
async def show_event_edit_menu(callback: CallbackQuery, state: FSMContext, callback_data: EventAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    event_id = callback_data.event_id
    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return
    await state.update_data(event_id=event_id, activity_id=event['activity_id'])
    event_name = event['name'] or event['activity_name']
    info_text = LEXICON_RU["msg_event_edit_menu"].format(event_name=event_name)
    if event.get("photo_id"):
        info_text += "\n\n🖼 <i>У события своя обложка. Лимит подписи к фото — 1024 символа.</i>"
    elif event.get("activity_photo_id"):
        info_text += "\n\n🖼 <i>Используется обложка активности (можно загрузить свою для этого события).</i>"
    keyboard = await get_event_edit_keyboard(
        event_id,
        is_recurring=(event.get('event_type') == 'recurring'),
        has_own_photo=bool(event.get('photo_id')),
    )
    await safe_edit_or_replace_text(callback, info_text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()

@router.callback_query(EventAction.filter(F.action == "delete_confirm"))
async def confirm_event_deletion(callback: CallbackQuery, callback_data: EventAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    event_id = callback_data.event_id
    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_already_deleted"], show_alert=True)
        return
    event_name = event['name'] or event['activity_name']
    text = LEXICON_RU["msg_event_delete_confirm"].format(event_name=event_name)
    keyboard = confirm_delete_keyboard("event", event_id) # Используем новую фабрику
    await safe_edit_or_replace_text(callback, text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()

@router.callback_query(ConfirmDeleteAction.filter(F.item_type == "event"))
async def process_event_deletion(callback: CallbackQuery, callback_data: ConfirmDeleteAction, scheduler: AsyncIOScheduler):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    event_id = callback_data.item_id
    event = await db.get_event(event_id)
    if not event:
        await callback.message.edit_text(LEXICON_RU["err_event_already_deleted"])
        await callback.answer()
        return
    event_name = event['name'] or event['activity_name']
    remove_event_jobs(event_id, scheduler)
    await db.delete_event(event_id)
    logger.warning(f"Admin {callback.from_user.id} deleted event {event_id}: {event_name}")
    await safe_edit_or_replace_text(callback, LEXICON_RU["msg_event_deleted"].format(event_name=html.escape(event_name)), reply_markup=get_back_to_menu_keyboard(), parse_mode="HTML")
    await callback.answer()

# --- FSM for Event Editing ---

@router.callback_query(EventEditAction.filter(F.action == "name"))
async def process_edit_event_name(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    await state.update_data(event_id=event_id)
    await state.set_state(EventEditStates.waiting_for_new_name)
    event = await db.get_event(event_id)
    current_name = event['name'] or event['activity_name']
    await callback.message.edit_text(
        LEXICON_RU["msg_event_edit_name"].format(current_name=html.escape(current_name or "")),
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_name)
async def update_event_name(message: Message, state: FSMContext):
    data = await state.get_data()
    event_id = data['event_id']
    new_name = message.text if message.text != '.' else None
    await db.update_event(event_id, name=new_name)
    await message.answer(LEXICON_RU["msg_event_name_updated"], reply_markup=await _get_event_edit_kb(event_id))
    await state.clear()

@router.callback_query(EventEditAction.filter(F.action == "description"))
async def process_edit_event_description(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    await state.update_data(event_id=event_id)
    await state.set_state(EventEditStates.waiting_for_new_description)
    event = await db.get_event(event_id)
    current_desc = event['description'] or event['activity_description']
    prompt_text = LEXICON_RU["msg_event_edit_description"].format(current_desc=html.escape(current_desc or ""))
    if effective_event_photo_id(event):
        prompt_text += (
            f"\n\nℹ️ <i>У события есть обложка. В Telegram подпись к фото ограничена "
            f"{TELEGRAM_CAPTION_LIMIT} символами — если карточка станет длиннее, она покажется без картинки.</i>"
        )
    await safe_edit_or_replace_text(
        callback,
        prompt_text,
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_description)
async def update_event_description(message: Message, state: FSMContext):
    data = await state.get_data()
    event_id = data['event_id']
    new_desc = message.text if message.text != '.' else None
    await db.update_event(event_id, description=new_desc)
    note = LEXICON_RU["msg_event_description_updated"]
    ev = await db.get_event(event_id)
    if ev and effective_event_photo_id(ev):
        eff_desc = new_desc if new_desc is not None else (ev.get("activity_description") or "")
        plain_len = caption_plain_length(eff_desc)
        ev_title = ev.get("name") or ev.get("activity_name") or ""
        ev_overhead = caption_plain_length(ev_title) + 180
        if plain_len + ev_overhead > CAPTION_SAFE_LIMIT:
            note += "\n\n" + caption_overflow_warning(plain_len, card_overhead=ev_overhead)
    await message.answer(note, reply_markup=await _get_event_edit_kb(event_id), parse_mode="HTML")
    await state.clear()


@router.callback_query(EventEditAction.filter(F.action == "photo"))
async def process_edit_event_photo(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    event_id = callback_data.event_id
    event = await db.get_event(event_id)
    if not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return
    await state.set_state(EventEditStates.waiting_for_new_photo)
    await state.update_data(event_id=event_id)
    event_name = event['name'] or event['activity_name']
    prompt = (
        f"🖼 <b>Обложка для события «{html.escape(event_name)}»</b>\n\n"
        f"Отправьте картинку (как фото, не файлом).\n\n"
        f"ℹ️ <i>Помните о лимите Telegram: подпись к фото — не более {TELEGRAM_CAPTION_LIMIT} символов.</i>"
    )
    await safe_edit_or_replace_text(callback, prompt, reply_markup=get_cancel_dialog_keyboard(), parse_mode="HTML")
    await callback.answer()


@router.message(EventEditStates.waiting_for_new_photo, F.photo)
async def update_event_photo(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    event_id = data['event_id']
    photo_id = message.photo[-1].file_id
    await db.update_event(event_id, photo_id=photo_id)
    await state.clear()
    ev = await db.get_event(event_id)
    note = "✅ Обложка события сохранена."
    if ev:
        eff_desc = ev.get("description") or ev.get("activity_description") or ""
        desc_len = caption_plain_length(eff_desc)
        ev_title = ev.get("name") or ev.get("activity_name") or ""
        ev_overhead = caption_plain_length(ev_title) + 180
        if desc_len + ev_overhead > CAPTION_SAFE_LIMIT:
            note += "\n\n" + caption_overflow_warning(desc_len, card_overhead=ev_overhead)
    from app.handlers.activity_handlers import show_event_card
    await message.answer(note, parse_mode="HTML")
    await show_event_card(message, event_id)


@router.message(EventEditStates.waiting_for_new_photo)
async def update_event_photo_invalid(message: Message):
    await message.answer(
        "Пожалуйста, отправьте именно картинку (как фото, не документом) или нажмите «Отмена».",
        reply_markup=get_cancel_dialog_keyboard(),
    )


@router.callback_query(EventEditAction.filter(F.action == "photo_del"))
async def delete_event_photo(callback: CallbackQuery, callback_data: EventEditAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    event_id = callback_data.event_id
    await db.update_event(event_id, photo_id=None)
    ev = await db.get_event(event_id)
    note = "Собственная обложка удалена."
    if ev and ev.get("activity_photo_id"):
        note += " Теперь будет показываться обложка активности."
    await callback.answer(note)
    from app.handlers.activity_handlers import show_event_card
    await show_event_card(callback, event_id)

@router.callback_query(EventEditAction.filter(F.action == "schedule"))
async def process_edit_event_schedule(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    event = await db.get_event(event_id)
    await state.update_data(event_id=event_id)
    try:
        if event['event_type'] == 'single':
            await state.set_state(EventEditStates.waiting_for_new_date)
            await callback.message.edit_text(
                LEXICON_RU["msg_event_edit_date"],
                parse_mode="HTML"
            )
        else:
            from app.utils import parse_weekdays
            current_weekdays = parse_weekdays(event.get('weekday'))
            await state.update_data(weekdays=current_weekdays)
            await state.set_state(EventEditStates.waiting_for_new_weekday)
            keyboard = get_weekday_keyboard(selected_weekdays=current_weekdays)
            await callback.message.edit_text(LEXICON_RU["msg_event_edit_weekdays"], reply_markup=keyboard)
    except TelegramBadRequest:
        if event['event_type'] == 'single':
            await callback.message.answer(
                LEXICON_RU["msg_event_edit_date"],
                parse_mode="HTML"
            )
        else:
            from app.utils import parse_weekdays
            current_weekdays = parse_weekdays(event.get('weekday'))
            await state.update_data(weekdays=current_weekdays)
            keyboard = get_weekday_keyboard(selected_weekdays=current_weekdays)
            await callback.message.answer(LEXICON_RU["msg_event_edit_weekdays"], reply_markup=keyboard)
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_date)
async def update_event_date(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    try:
        naive = datetime.strptime(message.text.replace(',', '.'), "%d.%m.%Y %H:%M")
        new_date = naive.replace(tzinfo=MOSCOW_TZ)
        data = await state.get_data()
        event_id = data['event_id']
        await db.update_event(event_id, event_date=new_date)
        bot = message.bot
        remove_event_jobs(event_id, scheduler)
        event = await db.get_event(event_id)
        if event:
            await schedule_event_jobs(event, bot, scheduler)
        await message.answer(LEXICON_RU["msg_event_date_updated"], reply_markup=await _get_event_edit_kb(event_id))
        await state.clear()
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_date_format"], parse_mode="HTML")

@router.callback_query(EventCreationAction.filter(F.action == "toggle_weekday"), EventEditStates.waiting_for_new_weekday)
async def update_event_weekday_toggle(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    data = await state.get_data()
    selected = set(data.get('weekdays', []))
    weekday = callback_data.weekday
    if weekday in selected:
        selected.remove(weekday)
    else:
        selected.add(weekday)
    selected_list = sorted(list(selected))
    await state.update_data(weekdays=selected_list)
    keyboard = get_weekday_keyboard(selected_weekdays=selected_list)
    try:
        await callback.message.edit_reply_markup(reply_markup=keyboard)
    except TelegramBadRequest:
        pass
    await callback.answer()

@router.callback_query(EventCreationAction.filter(F.action == "confirm_weekdays"), EventEditStates.waiting_for_new_weekday)
async def update_event_weekday_confirm(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected = data.get('weekdays', [])
    if not selected:
        await callback.answer(LEXICON_RU["err_event_no_weekdays_selected"], show_alert=True)
        return
    weekday_str = ",".join(map(str, sorted(selected)))
    await state.update_data(weekday=weekday_str)
    await state.set_state(EventEditStates.waiting_for_new_time)

    text = LEXICON_RU["msg_event_edit_time_recurring"].format(weekdays=format_weekdays(weekday_str))
    try:
        await callback.message.edit_text(text, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_time)
async def update_event_time(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    try:
        new_time = datetime.strptime(message.text, "%H:%M").time()
        data = await state.get_data()
        event_id = data['event_id']
        weekday = data['weekday']
        await db.update_event(event_id, weekday=weekday, event_time=new_time)
        bot = message.bot
        remove_event_jobs(event_id, scheduler)
        event = await db.get_event(event_id)
        if event:
            await schedule_event_jobs(event, bot, scheduler)
        await message.answer(LEXICON_RU["msg_event_schedule_updated"], reply_markup=await _get_event_edit_kb(event_id))
        await state.clear()
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_time_format"], parse_mode="HTML")

@router.callback_query(EventEditAction.filter(F.action == "cost"))
async def process_edit_event_cost(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    event = await db.get_event(event_id)
    await state.update_data(event_id=event_id, activity_id=event.get('activity_id'))
    await state.set_state(EventEditStates.waiting_for_new_cost)
    current_cost = format_amount(event['cost'])
    text = LEXICON_RU["msg_event_edit_cost"].format(current_cost=current_cost, currency_symbol=CURRENCY_SYMBOL)
    if event.get('allow_manual_registration'):
        single_c = format_amount(event['single_cost'] if event.get('single_cost') is not None else event['cost'])
        text += f"Режим: <b>🎟 Открыто для разового участия ({single_c} {CURRENCY_SYMBOL})</b>\n\n"
    elif event.get('activity_id') != 1:
        text += "Режим: <b>🔒 Только по подписке на активность</b>\n\n"
    if event.get('activity_id') == 1:
        text += LEXICON_RU["msg_event_edit_cost_warning"]
    text += LEXICON_RU["msg_event_edit_cost_prompt"]
    await callback.message.edit_text(text, reply_markup=get_cancel_dialog_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_cost)
async def update_event_cost(message: Message, state: FSMContext):
    try:
        new_cost = Decimal(message.text.replace(',', '.'))
        if new_cost < 0:
            raise ValueError()
        data = await state.get_data()
        event_id = data['event_id']
        activity_id = data.get('activity_id')
        if activity_id == 1:
            await db.update_event(event_id, cost=str(new_cost), allow_manual_registration=False, single_cost=None)
            await message.answer(LEXICON_RU["msg_event_cost_updated"], reply_markup=await _get_event_edit_kb(event_id))
            await state.clear()
        else:
            from app.keyboards import get_event_access_mode_keyboard
            await state.update_data(new_cost=str(new_cost))
            await state.set_state(EventEditStates.waiting_for_new_access_mode)
            await message.answer(
                LEXICON_RU["msg_event_ask_access_mode"],
                reply_markup=get_event_access_mode_keyboard(),
                parse_mode="HTML"
            )
    except (InvalidOperation, ValueError):
        await message.reply(LEXICON_RU["err_event_invalid_cost"])


@router.callback_query(EventCreationAction.filter(F.action == "set_access"), EventEditStates.waiting_for_new_access_mode)
async def update_event_access_mode(callback: CallbackQuery, state: FSMContext, callback_data: EventCreationAction):
    data = await state.get_data()
    event_id = data['event_id']
    new_cost = data['new_cost']
    if callback_data.allow_single:
        await state.set_state(EventEditStates.waiting_for_new_single_cost)
        await callback.message.edit_text(
            LEXICON_RU["msg_event_ask_single_cost"].format(
                sub_cost=format_amount(Decimal(str(new_cost))),
                currency_symbol=CURRENCY_SYMBOL
            ),
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML"
        )
    else:
        await db.update_event(event_id, cost=new_cost, allow_manual_registration=False, single_cost=None)
        await callback.message.edit_text(
            LEXICON_RU["msg_event_cost_updated"],
            reply_markup=await _get_event_edit_kb(event_id),
            parse_mode="HTML"
        )
        await state.clear()
    await callback.answer()


@router.message(EventEditStates.waiting_for_new_single_cost)
async def update_event_single_cost(message: Message, state: FSMContext):
    data = await state.get_data()
    event_id = data['event_id']
    new_cost = data['new_cost']
    try:
        raw_text = message.text.strip()
        if raw_text == '.':
            single_cost = Decimal(str(new_cost))
        else:
            single_cost = Decimal(raw_text.replace(',', '.'))
            if single_cost < 0:
                raise ValueError()
        await db.update_event(
            event_id,
            cost=new_cost,
            allow_manual_registration=True,
            single_cost=str(single_cost)
        )
        await message.answer(LEXICON_RU["msg_event_cost_updated"], reply_markup=await _get_event_edit_kb(event_id))
        await state.clear()
    except (InvalidOperation, ValueError):
        await message.reply(LEXICON_RU["err_event_invalid_cost"])

@router.callback_query(EventEditAction.filter(F.action == "link"))
async def process_edit_event_link(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    await state.update_data(event_id=event_id)
    await state.set_state(EventEditStates.waiting_for_new_link)
    event = await db.get_event(event_id)
    await callback.message.edit_text(
        LEXICON_RU["msg_event_edit_link"].format(current_link=html.escape(event['link'] or "")),
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(EventEditStates.waiting_for_new_link)
async def update_event_link(message: Message, state: FSMContext):
    data = await state.get_data()
    event_id = data['event_id']
    await db.update_event(event_id, link=message.text)
    await message.answer(LEXICON_RU["msg_event_link_updated"], reply_markup=await _get_event_edit_kb(event_id))
    await state.clear()

@router.callback_query(EventEditAction.filter(F.action == "reminder"))
async def process_edit_event_reminder(callback: CallbackQuery, state: FSMContext, callback_data: EventEditAction):
    event_id = callback_data.event_id
    await state.update_data(event_id=event_id)
    await state.set_state(EventEditStates.waiting_for_new_reminder_time)
    event = await db.get_event(event_id)
    current_time = event['reminder_time'] or 0
    current_time_str = f"За {current_time} мин." if current_time else LEXICON_RU["msg_event_no_reminder"]
    await callback.message.edit_text(
        LEXICON_RU["msg_event_edit_reminder_time"].format(current_time_str=current_time_str),
        reply_markup=get_reminder_time_presets_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("rem_preset_"), EventEditStates.waiting_for_new_reminder_time)
async def update_event_reminder_time_preset(callback: CallbackQuery, state: FSMContext, scheduler: AsyncIOScheduler):
    await callback.answer()
    new_time = int(callback.data.replace("rem_preset_", ""))
    data = await state.get_data()
    event_id = data['event_id']
    await state.update_data(reminder_time=new_time)
    if new_time > 0:
        await state.set_state(EventEditStates.waiting_for_new_reminder_text)
        event = await db.get_event(event_id)
        default_reminder = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])
        current_tpl = (event.get('reminder_text') if event else None) or default_reminder
        rendered_preview = await _build_live_reminder_preview(dict(event) if event else data, new_time, current_tpl)
        keyboard = get_use_default_keyboard(
            LEXICON_RU["btn_use_default_reminder"],
            EventCreationAction(action="use_default_reminder").pack()
        )
        await callback.message.edit_text(
            LEXICON_RU["msg_event_edit_reminder_text"].format(
                rendered_preview=rendered_preview,
                default_reminder=html.escape(current_tpl),
                vars_help=REMINDER_VARIABLES_HELP_TEXT
            ),
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    else:
        await db.update_event(event_id, reminder_time=0, reminder_text=None)
        try:
            scheduler.remove_job(f"event_reminder_{event_id}")
        except Exception:
            pass
        await callback.message.edit_text(LEXICON_RU["msg_event_reminder_disabled"], reply_markup=await _get_event_edit_kb(event_id))
        await state.clear()


@router.message(EventEditStates.waiting_for_new_reminder_time)
async def update_event_reminder_time(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    try:
        new_time = int(message.text)
        if new_time < 0:
            raise ValueError()
        data = await state.get_data()
        event_id = data['event_id']
        await state.update_data(reminder_time=new_time)
        if new_time > 0:
            await state.set_state(EventEditStates.waiting_for_new_reminder_text)
            event = await db.get_event(event_id)
            default_reminder = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])
            current_tpl = (event.get('reminder_text') if event else None) or default_reminder
            rendered_preview = await _build_live_reminder_preview(dict(event) if event else data, new_time, current_tpl)
            keyboard = get_use_default_keyboard(
                LEXICON_RU["btn_use_default_reminder"],
                EventCreationAction(action="use_default_reminder").pack()
            )
            await message.answer(
                LEXICON_RU["msg_event_edit_reminder_text"].format(
                    rendered_preview=rendered_preview,
                    default_reminder=html.escape(current_tpl),
                    vars_help=REMINDER_VARIABLES_HELP_TEXT
                ),
                reply_markup=keyboard,
                parse_mode="HTML"
            )
        else:
            await db.update_event(event_id, reminder_time=0, reminder_text=None)
            try:
                scheduler.remove_job(f"event_reminder_{event_id}")
            except Exception:
                pass
            await message.answer(LEXICON_RU["msg_event_reminder_disabled"], reply_markup=await _get_event_edit_kb(event_id))
            await state.clear()
    except ValueError:
        await message.reply(LEXICON_RU["err_event_invalid_reminder_time"])

@router.callback_query(EventCreationAction.filter(F.action == "use_default_reminder"), EventEditStates.waiting_for_new_reminder_text)
async def update_event_reminder_use_default(callback: CallbackQuery, state: FSMContext, scheduler: AsyncIOScheduler):
    await callback.answer()
    data = await state.get_data()
    event_id = data['event_id']
    reminder_time = data['reminder_time']
    event = await db.get_event(event_id)
    default_reminder = await db.get_setting('default_reminder_text', LEXICON_RU["default_reminder"])
    reminder_text = (event.get('reminder_text') if event else None) or default_reminder
    await db.update_event(event_id, reminder_time=reminder_time, reminder_text=reminder_text)
    event = await db.get_event(event_id)
    remove_event_jobs(event_id, scheduler)
    if event:
        await schedule_event_jobs(event, callback.bot, scheduler)
    await callback.message.edit_text(LEXICON_RU["msg_event_reminder_updated"], reply_markup=await _get_event_edit_kb(event_id))
    await state.clear()


@router.message(EventEditStates.waiting_for_new_reminder_text)
async def update_event_reminder_text(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    data = await state.get_data()
    event_id = data['event_id']
    reminder_time = data['reminder_time']
    reminder_text = message.text if message.text != '.' else LEXICON_RU["default_reminder"]
    await db.update_event(event_id, reminder_time=reminder_time, reminder_text=reminder_text)
    bot = message.bot
    event = await db.get_event(event_id)
    remove_event_jobs(event_id, scheduler)
    if event:
        await schedule_event_jobs(event, bot, scheduler)
    await message.answer(LEXICON_RU["msg_event_reminder_updated"], reply_markup=await _get_event_edit_kb(event_id))
    await state.clear()


@router.callback_query(GraceCreditAction.filter())
async def process_grace_credit_click(callback: CallbackQuery, callback_data: GraceCreditAction, bot: Bot):
    event_id = callback_data.event_id
    user_telegram_id = callback.from_user.id

    # 1. Получаем пользователя и событие
    user = await db.get_user(telegram_id=user_telegram_id)
    event = await db.get_event(event_id)

    if not user:
        await callback.answer("❌ Пользователь не найден.", show_alert=True)
        return

    if not event:
        await callback.answer("❌ Событие не найдено или удалено.", show_alert=True)
        return

    fee = event['cost']
    if event.get('single_cost') is not None and event.get('activity_id') and event.get('activity_id') != 1:
        is_sub = await db.is_user_subscribed(user_telegram_id, event['activity_id'])
        if not is_sub:
            fee = event['single_cost']
    event_name = event['name'] or event['activity_name']
    escaped_event_name = html.escape(event_name)
    fund_user_id = SYSTEM_FUND_USER_ID

    # 2. Оборачиваем в транзакцию с FOR UPDATE на пользователя
    async with db.pool.connection() as conn:
        async with conn.transaction():
            treasury_id = await db._get_or_create_treasury_id(conn)
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT balance, grace_credit_used FROM users WHERE id = %s FOR UPDATE", (user['id'],))
                db_user = await cur.fetchone()

            if not db_user:
                await callback.answer("❌ Пользователь не найден в БД.", show_alert=True)
                return

            balance = db_user['balance']
            grace_credit_used = db_user['grace_credit_used']

            # 3. Проверяем баланс и кредит повторно (защита от двойного клика)
            if balance >= fee:
                # Вдруг баланс уже пополнен? Списываем без кредита в Игровую казну (treasury_id)!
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

                # Обновляем сообщение в чате
                next_run_dt = event['event_date'] or datetime.now()
                start_time_str = f"\n🕒 Начало: {next_run_dt.strftime('%d.%m.%Y в %H:%M')}" if event['event_date'] else ""

                success_text = (
                    f"▶️ <b>Вы подтвердили участие в событии: «{escaped_event_name}»</b>\n"
                    f"🔗 Ссылка для подключения: {event.get('link') or '—'}{start_time_str}\n\n"
                    f"С вашего счета списано {format_amount(fee)} {CURRENCY_SYMBOL} за участие (кредит не использован, так как баланс был достаточен)."
                )
                await callback.message.edit_text(success_text, parse_mode="HTML", reply_markup=None)
                await callback.answer("✅ Участие подтверждено!")
                return

            if grace_credit_used:
                await callback.answer("❌ Вы уже использовали свой кредит доверия. Пожалуйста, пополните баланс.", show_alert=True)
                await callback.message.edit_reply_markup(reply_markup=None)
                return

            # 4. Проводим списание по кредиту доверия в Игровую казну (treasury_id)
            await conn.execute(
                "UPDATE users SET balance = balance - %s, grace_credit_used = TRUE WHERE id = %s",
                (fee, user['id'])
            )
            await conn.execute(
                "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment) VALUES (%s, %s, %s, 'event_fee', %s)",
                (user['id'], treasury_id, fee, f"Оплата за событие (кредит): {event_name}")
            )
            await conn.execute("UPDATE users SET transaction_count = transaction_count + 1 WHERE id = %s", (user['id'],))
            await conn.execute(
                "UPDATE users SET balance = balance + %s WHERE id = %s",
                (fee, treasury_id)
            )

            # 5. Обновляем сообщение пользователя
            next_run_dt = event['event_date'] or datetime.now()
            start_time_str = f"\n🕒 Начало: {next_run_dt.strftime('%d.%m.%Y в %H:%M')}" if event['event_date'] else ""

            success_text = (
                f"▶️ <b>Вы получили кредит и подтвердили участие в событии: «{escaped_event_name}»</b>\n"
                f"🔗 Ссылка для подключения: {event.get('link') or '—'}{start_time_str}\n\n"
                f"С вашего счета списано {format_amount(fee)} {CURRENCY_SYMBOL} за участие в долг.\n"
                f"Кредит доверия активирован. Пожалуйста, пополните счет перед следующим событием."
            )
            await callback.message.edit_text(success_text, parse_mode="HTML", reply_markup=None)
            await callback.answer("✅ Кредит получен, участие подтверждено!")


# --- ADMIN: SINGLE-OCCURRENCE SCHEDULE OVERRIDES (WEEKLY RESCHEDULE / CANCEL) ---

def collect_schedule_override_slots(
    events: list[dict],
    week: int = 0,
    now: datetime | None = None,
) -> tuple[date, date, list[dict]]:
    """
    Собирает список вхождений регулярных событий на 7-дневное окно `week`
    (0 = ближайшие 7 дней начиная с сегодня, 1 = следующая неделя и т.д.).
    """
    if now is None:
        now = datetime.now(MOSCOW_TZ)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=MOSCOW_TZ)
    else:
        now = now.astimezone(MOSCOW_TZ)

    week = max(0, min(int(week), 8))
    start_date = now.date() + timedelta(days=7 * week)
    end_date = start_date + timedelta(days=6)

    slots: list[dict] = []
    for ev in events:
        if ev.get("event_type") != "recurring":
            continue
        entries = get_recurring_occurrence_entries(
            weekday_val=ev.get("weekday"),
            event_time=ev.get("event_time"),
            start_date=start_date,
            end_date_window=end_date,
            event_end_date=ev.get("end_date"),
            schedule_overrides=ev.get("schedule_overrides"),
        )
        ev_label = ev.get("name") or ev.get("activity_name") or f"Событие #{ev.get('id')}"
        for ent in entries:
            eff_dt = ent["effective_dt"]
            base_dt = ent["base_dt"]
            status = ent["status"]
            # Скрываем уже прошедшие сегодняшние слоты (кроме перенесённых в будущее)
            if status == "cancelled" and base_dt < now:
                continue
            if status != "cancelled" and eff_dt is not None and eff_dt < now:
                continue
            slots.append({
                "event_id": int(ev["id"]),
                "event_label": ev_label,
                "original_date": ent["original_date"],
                "base_dt": base_dt,
                "effective_dt": eff_dt,
                "status": status,
            })

    slots.sort(key=lambda s: (s["effective_dt"] or s["base_dt"], s["original_date"], s["event_id"]))
    return start_date, end_date, slots


async def _render_eso_list(
    target: CallbackQuery | Message,
    scope: str,
    target_id: int,
    week: int,
):
    """Отображает недельный список дат регулярных занятий для разового переноса/отмены."""
    week = max(0, min(int(week), 8))
    if scope == "act":
        activity = await db.get_activity(target_id)
        if not activity:
            if isinstance(target, CallbackQuery):
                await target.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
            return
        events = await db.get_events_for_activity(target_id)
        for ev in events:
            ev.setdefault("activity_name", activity["name"])
        title = html.escape(activity["name"])
    else:
        event = await db.get_event(target_id)
        if not event:
            if isinstance(target, CallbackQuery):
                await target.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
            return
        events = [event]
        title = html.escape(event["name"] or event["activity_name"])

    start_date, end_date, slots = collect_schedule_override_slots(events, week=week)
    period_str = f"{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}"
    text = LEXICON_RU["msg_eso_list_header"].format(title=title, period=period_str)
    if not slots:
        text += LEXICON_RU["msg_eso_list_empty"]

    kb = get_schedule_overrides_list_keyboard(
        slots=slots,
        scope=scope,
        target_id=target_id,
        week=week,
    )
    if isinstance(target, CallbackQuery):
        await safe_edit_or_replace_text(target, text, reply_markup=kb, parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")


async def _render_eso_item_card(
    target: CallbackQuery | Message,
    scope: str,
    target_id: int,
    event_id: int,
    orig_date: date,
    week: int,
    notice_prefix: str = "",
):
    """Отображает карточку конкретного занятия (даты) с кнопками переноса/отмены/сброса."""
    event = await db.get_event(event_id)
    if not event or event.get("event_type") != "recurring" or event.get("event_time") is None:
        if isinstance(target, CallbackQuery):
            await target.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        else:
            await target.answer(LEXICON_RU["err_event_not_found"])
        return

    base_dt = datetime.combine(orig_date, event["event_time"], tzinfo=MOSCOW_TZ)
    overrides_map = normalize_schedule_overrides(event.get("schedule_overrides"))
    ov = overrides_map.get(orig_date)

    orig_wd = WEEKDAYS_SHORT_RU[orig_date.weekday()]
    base_str = f"{orig_wd}, {orig_date.strftime('%d.%m.%Y')} в {base_dt.strftime('%H:%M')} ({MSK_LABEL})"

    if ov and ov.get("is_cancelled"):
        status = "cancelled"
        status_str = "🚫 <b>Отменено на эту дату</b>"
    elif ov and ov.get("new_datetime") is not None and ov["new_datetime"] != base_dt:
        status = "rescheduled"
        new_dt = ov["new_datetime"]
        new_wd = WEEKDAYS_SHORT_RU[new_dt.weekday()]
        status_str = f"🔄 <b>Перенесено на {new_wd}, {new_dt.strftime('%d.%m.%Y в %H:%M')} ({MSK_LABEL})</b>"
    else:
        status = "normal"
        status_str = "✅ По базовому расписанию"

    event_name = html.escape(event["name"] or event["activity_name"] or "Событие")
    body = LEXICON_RU["msg_eso_item_card"].format(
        event_name=event_name,
        base_str=base_str,
        status_str=status_str,
    )
    text = f"{notice_prefix}\n\n{body}" if notice_prefix else body

    kb = get_schedule_override_item_keyboard(
        scope=scope,
        target_id=target_id,
        event_id=event_id,
        orig_date=orig_date,
        week=week,
        status=status,
    )
    if isinstance(target, CallbackQuery):
        await safe_edit_or_replace_text(target, text, reply_markup=kb, parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")


def _parse_orig_date_code(code: str) -> date | None:
    try:
        return datetime.strptime(code, "%Y%m%d").date()
    except (ValueError, TypeError):
        return None


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "list"))
async def eso_list_handler(callback: CallbackQuery, state: FSMContext, callback_data: EventScheduleOverrideAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    await state.clear()
    await _render_eso_list(callback, callback_data.scope, callback_data.target_id, callback_data.week)
    await callback.answer()


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "pick"))
async def eso_pick_handler(callback: CallbackQuery, state: FSMContext, callback_data: EventScheduleOverrideAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    await state.clear()
    orig_date = _parse_orig_date_code(callback_data.orig_date)
    if not orig_date:
        await callback.answer("❌ Некорректная дата.", show_alert=True)
        return
    await _render_eso_item_card(
        callback,
        scope=callback_data.scope,
        target_id=callback_data.target_id,
        event_id=callback_data.event_id,
        orig_date=orig_date,
        week=callback_data.week,
    )
    await callback.answer()


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "time"))
async def eso_prompt_time_handler(callback: CallbackQuery, state: FSMContext, callback_data: EventScheduleOverrideAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    orig_date = _parse_orig_date_code(callback_data.orig_date)
    event = await db.get_event(callback_data.event_id)
    if not orig_date or not event or event.get("event_time") is None:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    await state.set_state(EventEditStates.waiting_for_override_time)
    await state.update_data(
        eso_scope=callback_data.scope,
        eso_target_id=callback_data.target_id,
        eso_event_id=callback_data.event_id,
        eso_orig_date=callback_data.orig_date,
        eso_week=callback_data.week,
    )
    back_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=EventScheduleOverrideAction(
                action="pick",
                scope=callback_data.scope,
                target_id=callback_data.target_id,
                event_id=callback_data.event_id,
                orig_date=callback_data.orig_date,
                week=callback_data.week,
            ).pack(),
        )
    ]])
    owd = WEEKDAYS_SHORT_RU[orig_date.weekday()]
    text = LEXICON_RU["msg_eso_prompt_time"].format(
        date_full=f"{owd}, {orig_date.strftime('%d.%m.%Y')}",
        event_name=html.escape(event["name"] or event["activity_name"] or "Событие"),
        base_time=event["event_time"].strftime("%H:%M"),
    )
    try:
        await callback.message.edit_text(text, reply_markup=back_kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=back_kb, parse_mode="HTML")
    await callback.answer()


@router.message(EventEditStates.waiting_for_override_time)
async def eso_save_time_handler(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    try:
        new_t = parse_reschedule_time(message.text or "")
    except ValueError:
        await message.reply(LEXICON_RU["err_eso_invalid_time"], parse_mode="HTML")
        return

    data = await state.get_data()
    event_id = int(data["eso_event_id"])
    scope = data["eso_scope"]
    target_id = int(data["eso_target_id"])
    week = int(data["eso_week"])
    orig_date = _parse_orig_date_code(data["eso_orig_date"])
    event = await db.get_event(event_id)
    if not orig_date or not event or event.get("event_time") is None:
        await state.clear()
        await message.answer(LEXICON_RU["err_event_not_found"])
        return

    new_dt = datetime.combine(orig_date, new_t, tzinfo=MOSCOW_TZ)
    if new_dt < datetime.now(MOSCOW_TZ):
        await message.reply(LEXICON_RU["err_eso_past_datetime"], parse_mode="HTML")
        return

    base_dt = datetime.combine(orig_date, event["event_time"], tzinfo=MOSCOW_TZ)
    if new_dt == base_dt:
        await db.delete_event_schedule_override(event_id, orig_date)
        notice = "✅ Время совпало с базовым — разовый перенос снят."
    else:
        await db.upsert_event_schedule_override(event_id, orig_date, new_datetime=new_dt, is_cancelled=False)
        notice = f"✅ Время на {orig_date.strftime('%d.%m')} изменено на <b>{new_t.strftime('%H:%M')} ({MSK_LABEL})</b> и перепланировано."

    updated_event = await db.get_event(event_id)
    if updated_event:
        await schedule_event_jobs(updated_event, message.bot, scheduler)

    await state.clear()
    await _render_eso_item_card(message, scope, target_id, event_id, orig_date, week, notice_prefix=notice)


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "move"))
async def eso_prompt_move_handler(callback: CallbackQuery, state: FSMContext, callback_data: EventScheduleOverrideAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    orig_date = _parse_orig_date_code(callback_data.orig_date)
    event = await db.get_event(callback_data.event_id)
    if not orig_date or not event:
        await callback.answer(LEXICON_RU["err_event_not_found"], show_alert=True)
        return

    await state.set_state(EventEditStates.waiting_for_override_datetime)
    await state.update_data(
        eso_scope=callback_data.scope,
        eso_target_id=callback_data.target_id,
        eso_event_id=callback_data.event_id,
        eso_orig_date=callback_data.orig_date,
        eso_week=callback_data.week,
    )
    back_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=EventScheduleOverrideAction(
                action="pick",
                scope=callback_data.scope,
                target_id=callback_data.target_id,
                event_id=callback_data.event_id,
                orig_date=callback_data.orig_date,
                week=callback_data.week,
            ).pack(),
        )
    ]])
    owd = WEEKDAYS_SHORT_RU[orig_date.weekday()]
    text = LEXICON_RU["msg_eso_prompt_datetime"].format(
        date_full=f"{owd}, {orig_date.strftime('%d.%m.%Y')}",
        event_name=html.escape(event["name"] or event["activity_name"] or "Событие"),
    )
    try:
        await callback.message.edit_text(text, reply_markup=back_kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=back_kb, parse_mode="HTML")
    await callback.answer()


@router.message(EventEditStates.waiting_for_override_datetime)
async def eso_save_move_handler(message: Message, state: FSMContext, scheduler: AsyncIOScheduler):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    orig_date = _parse_orig_date_code(data.get("eso_orig_date", ""))
    if not orig_date:
        await state.clear()
        return

    try:
        new_dt = parse_reschedule_datetime(message.text or "", reference_date=orig_date)
    except ValueError:
        await message.reply(LEXICON_RU["err_eso_invalid_datetime"], parse_mode="HTML")
        return

    if new_dt < datetime.now(MOSCOW_TZ):
        await message.reply(LEXICON_RU["err_eso_past_datetime"], parse_mode="HTML")
        return

    event_id = int(data["eso_event_id"])
    scope = data["eso_scope"]
    target_id = int(data["eso_target_id"])
    week = int(data["eso_week"])
    event = await db.get_event(event_id)
    if not event or event.get("event_time") is None:
        await state.clear()
        await message.answer(LEXICON_RU["err_event_not_found"])
        return

    base_dt = datetime.combine(orig_date, event["event_time"], tzinfo=MOSCOW_TZ)
    if new_dt == base_dt:
        await db.delete_event_schedule_override(event_id, orig_date)
        notice = "✅ Дата и время совпали с базовым расписанием — перенос снят."
    else:
        await db.upsert_event_schedule_override(event_id, orig_date, new_datetime=new_dt, is_cancelled=False)
        nwd = WEEKDAYS_SHORT_RU[new_dt.weekday()]
        notice = f"✅ Занятие перенесено на <b>{nwd}, {new_dt.strftime('%d.%m.%Y в %H:%M')} ({MSK_LABEL})</b> и перепланировано."

    updated_event = await db.get_event(event_id)
    if updated_event:
        await schedule_event_jobs(updated_event, message.bot, scheduler)

    await state.clear()
    await _render_eso_item_card(message, scope, target_id, event_id, orig_date, week, notice_prefix=notice)


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "cancel"))
async def eso_cancel_occurrence_handler(
    callback: CallbackQuery,
    state: FSMContext,
    callback_data: EventScheduleOverrideAction,
    scheduler: AsyncIOScheduler,
):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    await state.clear()
    orig_date = _parse_orig_date_code(callback_data.orig_date)
    if not orig_date:
        await callback.answer("❌ Некорректная дата.", show_alert=True)
        return

    await db.upsert_event_schedule_override(callback_data.event_id, orig_date, new_datetime=None, is_cancelled=True)
    updated_event = await db.get_event(callback_data.event_id)
    if updated_event:
        await schedule_event_jobs(updated_event, callback.bot, scheduler)

    await _render_eso_item_card(
        callback,
        scope=callback_data.scope,
        target_id=callback_data.target_id,
        event_id=callback_data.event_id,
        orig_date=orig_date,
        week=callback_data.week,
        notice_prefix=f"🚫 Занятие на {orig_date.strftime('%d.%m.%Y')} отменено. Следующие недели не затронуты.",
    )
    await callback.answer("🚫 Занятие отменено на эту дату")


@router.callback_query(EventScheduleOverrideAction.filter(F.action == "restore"))
async def eso_restore_occurrence_handler(
    callback: CallbackQuery,
    state: FSMContext,
    callback_data: EventScheduleOverrideAction,
    scheduler: AsyncIOScheduler,
):
    if not await is_admin(callback.from_user.id):
        await callback.answer("❌ У вас нет прав.", show_alert=True)
        return
    await state.clear()
    orig_date = _parse_orig_date_code(callback_data.orig_date)
    if not orig_date:
        await callback.answer("❌ Некорректная дата.", show_alert=True)
        return

    await db.delete_event_schedule_override(callback_data.event_id, orig_date)
    updated_event = await db.get_event(callback_data.event_id)
    if updated_event:
        await schedule_event_jobs(updated_event, callback.bot, scheduler)

    await _render_eso_item_card(
        callback,
        scope=callback_data.scope,
        target_id=callback_data.target_id,
        event_id=callback_data.event_id,
        orig_date=orig_date,
        week=callback_data.week,
        notice_prefix=f"♻️ Занятие на {orig_date.strftime('%d.%m.%Y')} возвращено к базовому расписанию.",
    )
    await callback.answer("♻️ Возвращено к базовому расписанию")

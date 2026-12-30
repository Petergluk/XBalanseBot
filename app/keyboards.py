# XBalanseBot/app/keyboards.py
# FULL FILE EMITTED: YES
# v2.5.1
# 2025-08-29 04:15:00
"""
Модуль для создания инлайн-клавиатур.

Версия 2.5.1:
- Полностью переведена логика создания callback_data на использование фабрик
  из `app.callbacks`, что повышает надежность и читаемость кода.
- Удалены устаревшие методы генерации callback_data на основе строк.

Версия 2.5.0:
- НОВАЯ ФУНКЦИЯ: `get_use_default_keyboard` - создает клавиатуру с кнопкой
  для использования значения по умолчанию (например, описания активности).
- НОВАЯ ФУНКЦИЯ: `get_event_creation_confirmation_keyboard` - создает
  клавиатуру для финального подтверждения создания события (`Сохранить`, `Отмена`).
- Исправлена ошибка в `get_activity_view_keyboard`: добавлена проверка на None для `get_next_run_time`.
"""
from datetime import date
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.callbacks import (
    GeneralAction, ActivityAction, ActivityEditAction, EventAction,
    EventEditAction, EventCreationAction, EventScheduleOverrideAction, SettingsAction, TransferAction,
    ConfirmDeleteAction, OfferAction, HelpAction, PrepayAction, DealAction, ReputationAction
)
from app.utils import get_next_run_time, format_weekdays, parse_weekdays, WEEKDAYS_SHORT_RU
from app.lexicon import LEXICON_RU

MSK_LABEL = "MSK"

WEEKDAYS_RU = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS_RU = [
    "Января", "Февраля", "Марта", "Апреля", "Мая", "Июня",
    "Июля", "Августа", "Сентября", "Октября", "Ноября", "Декабря"
]
ACTIVITY_ICONS = ["🧘‍♀️", "☀️", "🌀", "🌐", "☸️", "☯️", "🕉", "🧿", "🏛", "🥁", "🎨", "📚", "💡", "🚀"]

def get_main_menu_keyboard(
    is_member: bool = False,
    invite_link: str | None = None,
    group_url: str | None = None,
    pending_deals_count: int = 0,
) -> InlineKeyboardMarkup:
    """Создает клавиатуру главного меню (сетка 4x2 без визуального шума)."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_event"], callback_data=GeneralAction(action="menu_event").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_activity"], callback_data=GeneralAction(action="menu_activity").pack()),
    )
    deals_label = f"Мои покупки ({pending_deals_count})" if pending_deals_count > 0 else "Мои покупки"
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_send"], callback_data=GeneralAction(action="menu_send").pack()),
        InlineKeyboardButton(text=deals_label, callback_data=DealAction(action="list").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_balance"], callback_data=GeneralAction(action="menu_balance_history").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_create_offer"], callback_data=GeneralAction(action="menu_create_offer").pack()),
    )
    if is_member:
        if group_url:
            group_btn = InlineKeyboardButton(text=LEXICON_RU["btn_go_to_group"], url=group_url)
        else:
            group_btn = InlineKeyboardButton(text=LEXICON_RU["btn_go_to_group"], callback_data=GeneralAction(action="get_invite_link").pack())
    else:
        if invite_link:
            group_btn = InlineKeyboardButton(text=LEXICON_RU["btn_join_group"], url=invite_link)
        else:
            group_btn = InlineKeyboardButton(text=LEXICON_RU["btn_enter_group"], callback_data=GeneralAction(action="get_invite_link").pack())
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_help"], callback_data=GeneralAction(action="menu_help").pack()),
        group_btn,
    )
    return builder.as_markup()


def get_welcome_bonus_keyboard(group_url: str | None = None) -> InlineKeyboardMarkup:
    """Клавиатура под сообщением о начислении welcome-бонуса со ссылкой на раздел справки об орфах."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="💡 Что такое орфы (Ӫ)?",
            callback_data=HelpAction(section="help_user_economy").pack(),
        )
    )
    if group_url:
        builder.row(
            InlineKeyboardButton(text="👋 Топик «Знакомство»", url=group_url),
            InlineKeyboardButton(text="🏠 Главное меню", callback_data=GeneralAction(action="main_menu").pack()),
        )
    else:
        builder.row(
            InlineKeyboardButton(text="🏠 Главное меню", callback_data=GeneralAction(action="main_menu").pack()),
        )
    return builder.as_markup()

def get_onboarding_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для согласия с правилами сообщества."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_onboarding_agree"], callback_data=GeneralAction(action="onboarding_agree").pack()))
    return builder.as_markup()

def get_back_to_menu_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру с кнопкой "Назад в меню"."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_menu"], callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()

def get_back_to_settings_keyboard(setting_action: str = None, back_action: str = "back_to_settings") -> InlineKeyboardMarkup:
    """Клавиатура с кнопкой Назад для возврата в меню настроек или подменю шаблонов из FSM."""
    builder = InlineKeyboardBuilder()
    if setting_action:
        builder.row(InlineKeyboardButton(text="🔄 Восстановить по умолчанию", callback_data=SettingsAction(action=f"reset_{setting_action}").pack()))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action=back_action).pack()))
    return builder.as_markup()

async def get_welcome_bonus_setting_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для меню настройки Welcome-бонуса с кнопкой редактирования приветствия."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_edit_message"], callback_data=SettingsAction(action="edit_bonus_message").pack()))
    builder.row(InlineKeyboardButton(text="🏦 Источник бонусов", callback_data=SettingsAction(action="menu_bonus_source").pack()))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_finance").pack()))
    return builder.as_markup()

def confirm_delete_keyboard(item_type: str, item_id: int) -> InlineKeyboardMarkup:
    """Создает клавиатуру с подтверждением удаления."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_yes_delete"], callback_data=ConfirmDeleteAction(item_type=item_type, item_id=item_id).pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()

def get_transfer_confirmation_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для подтверждения перевода."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_confirm"], callback_data=TransferAction(action="confirm").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=TransferAction(action="cancel").pack())
    )
    return builder.as_markup()

def get_use_default_keyboard(button_text: str, callback_data: str) -> InlineKeyboardMarkup:
    """Создает клавиатуру с кнопкой значения по умолчанию и кнопкой отмены."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=button_text, callback_data=callback_data))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()))
    return builder.as_markup()


def get_activity_end_date_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура выбора срока действия активности (с кнопкой 'Без ограничений' и отменой)."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_event_no_end_date"],
            callback_data=ActivityAction(action="no_end_date", activity_id=0).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_cancel"],
            callback_data=GeneralAction(action="cancel_dialog").pack(),
        )
    )
    return builder.as_markup()

def get_event_creation_confirmation_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для финального подтверждения создания события."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_save"], callback_data=EventCreationAction(action="confirm_create").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()

async def get_activities_keyboard(activities: list, user_subscriptions_ids: set, is_admin: bool, general_events_count: int | None = None) -> InlineKeyboardMarkup:
    """Создает клавиатуру со списком активностей-категорий."""
    builder = InlineKeyboardBuilder()
    for activity in activities:
        is_subscribed = activity['id'] in user_subscriptions_ids
        display_name = activity['name']
        if activity['id'] == 1:
            if not is_admin and general_events_count is not None and general_events_count == 0:
                continue
            display_name = LEXICON_RU["text_general_events"]
            icon = "✅" if is_subscribed else "📢"
            if general_events_count is not None:
                suffix = f" ({general_events_count})" if general_events_count > 0 else " (нет событий)"
                button_text = f"{icon} {display_name}{suffix}"
            else:
                button_text = f"{icon} {display_name}"
        else:
            base_icon = ACTIVITY_ICONS[activity['id'] % len(ACTIVITY_ICONS)]
            icon = "✅" if is_subscribed else base_icon
            button_text = f"{icon} {display_name}"

        builder.row(InlineKeyboardButton(text=button_text, callback_data=ActivityAction(action="view", activity_id=activity['id']).pack()))

    if is_admin:
        builder.row(
            InlineKeyboardButton(text=LEXICON_RU["btn_create_activity"], callback_data=GeneralAction(action="admin_create_activity").pack()),
            InlineKeyboardButton(text=LEXICON_RU["btn_edit_activities_desc"], callback_data=SettingsAction(action="edit_activities_desc").pack())
        )

    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_menu"], callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()

async def get_activity_view_keyboard(activity_name: str, activity_id: int, events: list, is_subscribed: bool, is_admin: bool, show_pass_button: bool = False, pass_sessions: int = 0) -> InlineKeyboardMarkup:
    """
    Создает клавиатуру для детального просмотра активности.
    Для администраторов добавляет панель управления.
    """
    builder = InlineKeyboardBuilder()

    actual_events = [
        e for e in events
        if get_next_run_time(
            e['event_type'],
            e.get('event_date'),
            e.get('weekday'),
            e.get('event_time'),
            e.get('last_run'),
            e.get('end_date'),
            schedule_overrides=e.get('schedule_overrides'),
        ) is not None
    ]

    for event in actual_events:
        event_name_display = event['name'] or activity_name
        next_run_dt = get_next_run_time(
            event['event_type'], event.get('event_date'), event.get('weekday'),
            event.get('event_time'), event.get('last_run'), event.get('end_date'),
            schedule_overrides=event.get('schedule_overrides'),
        )
        if next_run_dt:
            wd_full = WEEKDAYS_RU[next_run_dt.weekday()]
            time_str = next_run_dt.strftime("%H:%M")
            button_text = f"{wd_full}, {event_name_display} в {time_str}"
        else:
            button_text = event_name_display
        builder.row(InlineKeyboardButton(text=button_text, callback_data=EventAction(action="view_in_activity", event_id=event['id']).pack()))

    if activity_id != 1: # Системную активность нельзя отписывать
        if is_subscribed:
            builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_unsubscribe_activity"], callback_data=ActivityAction(action="unsubscribe_confirm", activity_id=activity_id).pack()))
        else:
            builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_subscribe_all_events"], callback_data=ActivityAction(action="subscribe", activity_id=activity_id).pack()))
        if show_pass_button:
            pass_btn_text = (
                f"🎟 Абонемент (ост. {pass_sessions}) — докупить"
                if pass_sessions > 0
                else "🎟 Купить абонемент (оплатить вперёд)"
            )
            builder.row(
                InlineKeyboardButton(
                    text=pass_btn_text,
                    callback_data=PrepayAction(action="act_menu", target_id=activity_id).pack(),
                )
            )

    if is_admin:
        has_recurring = any(e.get('event_type') == 'recurring' for e in events)
        if has_recurring:
            builder.row(
                InlineKeyboardButton(
                    text=LEXICON_RU["btn_activity_schedule_overrides"],
                    callback_data=EventScheduleOverrideAction(
                        action="list", scope="act", target_id=activity_id, week=0
                    ).pack(),
                )
            )
        builder.row(
            InlineKeyboardButton(text=LEXICON_RU["btn_edit"], callback_data=ActivityAction(action="edit_menu", activity_id=activity_id).pack()),
            InlineKeyboardButton(text=LEXICON_RU["btn_create_event"], callback_data=EventCreationAction(action="select_activity", activity_id=activity_id).pack()),
        )
        builder.row(
            InlineKeyboardButton(text=LEXICON_RU["btn_list_subscribers"], callback_data=ActivityAction(action="list_subscribers", activity_id=activity_id).pack()),
            InlineKeyboardButton(text="📣 Анонс", callback_data=ActivityAction(action="announce", activity_id=activity_id).pack()),
        )

    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_activities"], callback_data=GeneralAction(action="back_to_activities").pack()))
    return builder.as_markup()


def get_broadcast_confirm_keyboard(activity_id: int) -> InlineKeyboardMarkup:
    """Клавиатура для подтверждения/отмены рассылки."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_broadcast_confirm"],
            callback_data=ActivityAction(action="broadcast_confirm", activity_id=activity_id).pack()
        ),
        InlineKeyboardButton(
            text=LEXICON_RU["btn_cancel"],
            callback_data=ActivityAction(action="broadcast_cancel", activity_id=activity_id).pack()
        )
    )
    return builder.as_markup()


def get_broadcast_schedule_keyboard(activity_id: int) -> InlineKeyboardMarkup:
    """Клавиатура для выбора: отправить сейчас или запланировать."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text=LEXICON_RU["btn_broadcast_now"],
        callback_data=ActivityAction(action="broadcast_now", activity_id=activity_id).pack()
    ))
    builder.row(InlineKeyboardButton(
        text=LEXICON_RU["btn_cancel"],
        callback_data=ActivityAction(action="broadcast_cancel", activity_id=activity_id).pack()
    ))
    return builder.as_markup()

def get_activity_edit_menu_keyboard(activity_id: int, has_photo: bool = False) -> InlineKeyboardMarkup:
    """
    Создает клавиатуру с опциями редактирования и удаления для конкретной активности.
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_name"], callback_data=ActivityEditAction(action="name", activity_id=activity_id).pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_desc"], callback_data=ActivityEditAction(action="description", activity_id=activity_id).pack())
    )
    photo_btns = [
        InlineKeyboardButton(
            text="🖼 Изменить фото" if has_photo else "🖼 Добавить фото",
            callback_data=ActivityEditAction(action="photo", activity_id=activity_id).pack(),
        )
    ]
    if has_photo:
        photo_btns.append(
            InlineKeyboardButton(
                text="🗑 Убрать фото",
                callback_data=ActivityEditAction(action="photo_del", activity_id=activity_id).pack(),
            )
        )
    builder.row(*photo_btns)
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_delete_activity"], callback_data=ActivityEditAction(action="delete_confirm", activity_id=activity_id).pack())
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_back_to_activity_view"], callback_data=ActivityAction(action="view", activity_id=activity_id).pack())
    )
    return builder.as_markup()

async def get_event_view_keyboard(
    event_id: int,
    activity_id: int,
    next_run_date: date,
    registration_status: str,
    is_admin: bool,
    single_cost_str: str | None = None,
    is_recurring: bool = False,
    prepay_button_text: str | None = None,
    prepay_callback_data: str | None = None,
) -> InlineKeyboardMarkup:
    """
    Создает клавиатуру для просмотра события.
    Для администраторов добавляет панель управления.
    """
    builder = InlineKeyboardBuilder()
    date_str = next_run_date.strftime('%d.%m')
    target_date_str = next_run_date.isoformat() if isinstance(next_run_date, date) else str(next_run_date)

    # Блок регистрации для пользователя
    if registration_status == "registered_manual":
        text = LEXICON_RU["btn_registered_manual"].format(date_str=date_str)
        cb = EventAction(action="cancel", event_id=event_id, target_date=target_date_str).pack()
        builder.row(InlineKeyboardButton(text=text, callback_data=cb))
    elif registration_status == "registered_auto":
        text = LEXICON_RU["btn_registered_auto"].format(date_str=date_str)
        cb = EventAction(action="cancel", event_id=event_id, target_date=target_date_str).pack()
        builder.row(InlineKeyboardButton(text=text, callback_data=cb))
    elif registration_status == "unregistered":
        if single_cost_str:
            text = f"➕ Записаться разово на {date_str} ({single_cost_str})"
        else:
            text = LEXICON_RU["btn_register_event"].format(date_str=date_str)
        cb = EventAction(action="register", event_id=event_id, target_date=target_date_str).pack()
        builder.row(InlineKeyboardButton(text=text, callback_data=cb))
    elif registration_status == "cancelled_auto":
        text = LEXICON_RU["btn_cancelled_auto"].format(date_str=date_str)
        cb = EventAction(action="register", event_id=event_id, target_date=target_date_str).pack()
        builder.row(InlineKeyboardButton(text=text, callback_data=cb))

    if prepay_button_text and prepay_callback_data:
        builder.row(InlineKeyboardButton(text=prepay_button_text, callback_data=prepay_callback_data))

    # Блок администратора
    if is_admin:
        if is_recurring:
            builder.row(
                InlineKeyboardButton(
                    text=LEXICON_RU["btn_event_schedule_override"],
                    callback_data=EventScheduleOverrideAction(
                        action="list", scope="ev", target_id=event_id, event_id=event_id, week=0
                    ).pack(),
                )
            )
        admin_buttons = [
            InlineKeyboardButton(text=LEXICON_RU["btn_edit"], callback_data=EventAction(action="edit_menu", event_id=event_id).pack()),
            InlineKeyboardButton(text=LEXICON_RU["btn_delete"], callback_data=EventAction(action="delete_confirm", event_id=event_id).pack())
        ]
        builder.row(*admin_buttons)

    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_activity"], callback_data=ActivityAction(action="view", activity_id=activity_id).pack()))
    return builder.as_markup()

async def get_activities_keyboard_for_event(activities: list) -> InlineKeyboardMarkup:
    """Создает клавиатуру со списком активностей для выбора при создании события."""
    builder = InlineKeyboardBuilder()
    for activity in activities:
        display_name = LEXICON_RU["text_general_events_for_all"] if activity['id'] == 1 else activity['name']
        builder.row(InlineKeyboardButton(text=display_name, callback_data=EventCreationAction(action="select_activity", activity_id=activity['id']).pack()))
    return builder.as_markup()

async def get_events_keyboard(events: list) -> InlineKeyboardMarkup:
    """Создает клавиатуру со списком событий."""
    builder = InlineKeyboardBuilder()
    weekdays_map = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

    for event_row in events:
        event = dict(event_row)
        next_run = get_next_run_time(
            event['event_type'],
            event.get('event_date'),
            event.get('weekday'),
            event.get('event_time'),
            event.get('last_run'),
            event.get('end_date'),
            schedule_overrides=event.get('schedule_overrides'),
        )

        if not next_run: continue # Пропускаем события без будущих запусков

        date_str = f"{next_run.day}.{next_run.strftime('%m')}"  # без ведущего нуля
        weekday_name = weekdays_map[next_run.weekday()]
        time_str = next_run.strftime('%H:%M')

        display_name = event.get('name') or event.get('activity_name')
        text = f"– {weekday_name} ({date_str}) – {display_name} | {time_str} {MSK_LABEL}"
        builder.row(InlineKeyboardButton(text=text, callback_data=EventAction(action="view", event_id=event['id']).pack()))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_menu"], callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()

async def get_event_details_keyboard(event_id: int) -> InlineKeyboardMarkup:
    """Создает клавиатуру для детального просмотра события."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_events"], callback_data=GeneralAction(action="back_to_events").pack()))
    return builder.as_markup()

async def get_event_edit_keyboard(event_id: int, is_recurring: bool = False, has_own_photo: bool = False) -> InlineKeyboardMarkup:
    """Создает клавиатуру с опциями редактирования для события."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_event_name"], callback_data=EventEditAction(action="name", event_id=event_id).pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_event_desc"], callback_data=EventEditAction(action="description", event_id=event_id).pack())
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_event_schedule"], callback_data=EventEditAction(action="schedule", event_id=event_id).pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_event_cost"], callback_data=EventEditAction(action="cost", event_id=event_id).pack())
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_event_link"], callback_data=EventEditAction(action="link", event_id=event_id).pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_event_reminder"], callback_data=EventEditAction(action="reminder", event_id=event_id).pack())
    )
    ev_photo_btns = [
        InlineKeyboardButton(
            text="🖼 Изменить фото" if has_own_photo else "🖼 Добавить фото",
            callback_data=EventEditAction(action="photo", event_id=event_id).pack(),
        )
    ]
    if has_own_photo:
        ev_photo_btns.append(
            InlineKeyboardButton(
                text="🗑 Убрать фото",
                callback_data=EventEditAction(action="photo_del", event_id=event_id).pack(),
            )
        )
    builder.row(*ev_photo_btns)
    if is_recurring:
        builder.row(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_event_schedule_override"],
                callback_data=EventScheduleOverrideAction(
                    action="list", scope="ev", target_id=event_id, event_id=event_id, week=0
                ).pack(),
            )
        )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_event_view"], callback_data=EventAction(action="view_in_activity", event_id=event_id).pack()))
    return builder.as_markup()


def get_schedule_overrides_list_keyboard(
    slots: list[dict],
    scope: str,
    target_id: int,
    week: int,
    max_week: int = 8,
) -> InlineKeyboardMarkup:
    """Клавиатура со списком конкретных дат регулярных занятий на выбранную неделю."""
    from app.utils import WEEKDAYS_SHORT_RU
    builder = InlineKeyboardBuilder()

    for slot in slots:
        orig_d = slot["original_date"]
        base_dt = slot["base_dt"]
        eff_dt = slot["effective_dt"]
        status = slot["status"]
        ev_id = int(slot["event_id"])
        ev_label = slot.get("event_label") or ""
        orig_wd = WEEKDAYS_SHORT_RU[orig_d.weekday()]
        orig_short = f"{orig_wd} {orig_d.strftime('%d.%m')}"
        base_t = base_dt.strftime("%H:%M")

        if status == "cancelled":
            btn_text = f"🚫 {orig_short} · {base_t} (отменено)"
        elif status == "rescheduled" and eff_dt is not None:
            if eff_dt.date() == orig_d:
                btn_text = f"🔄 {orig_short} · {eff_dt.strftime('%H:%M')} (было {base_t})"
            else:
                new_wd = WEEKDAYS_SHORT_RU[eff_dt.weekday()]
                btn_text = f"🔄 {orig_short} → {new_wd} {eff_dt.strftime('%d.%m %H:%M')}"
        else:
            btn_text = f"📌 {orig_short} · {base_t}"

        if scope == "act" and ev_label:
            short_ev = ev_label[:22] + ("…" if len(ev_label) > 22 else "")
            btn_text = f"{btn_text} · {short_ev}"

        builder.row(
            InlineKeyboardButton(
                text=btn_text,
                callback_data=EventScheduleOverrideAction(
                    action="pick",
                    scope=scope,
                    target_id=target_id,
                    event_id=ev_id,
                    orig_date=orig_d.strftime("%Y%m%d"),
                    week=week,
                ).pack(),
            )
        )

    nav_row = []
    if week > 0:
        nav_row.append(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_eso_prev_week"],
                callback_data=EventScheduleOverrideAction(
                    action="list", scope=scope, target_id=target_id,
                    event_id=target_id if scope == "ev" else 0, week=week - 1
                ).pack(),
            )
        )
    if week < max_week:
        nav_row.append(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_eso_next_week"],
                callback_data=EventScheduleOverrideAction(
                    action="list", scope=scope, target_id=target_id,
                    event_id=target_id if scope == "ev" else 0, week=week + 1
                ).pack(),
            )
        )
    if nav_row:
        builder.row(*nav_row)

    if scope == "act":
        builder.row(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_back_to_activity"],
                callback_data=ActivityAction(action="view", activity_id=target_id).pack(),
            )
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_back_to_event_view"],
                callback_data=EventAction(action="view_in_activity", event_id=target_id).pack(),
            )
        )
    return builder.as_markup()


def get_schedule_override_item_keyboard(
    scope: str,
    target_id: int,
    event_id: int,
    orig_date: date,
    week: int,
    status: str,
) -> InlineKeyboardMarkup:
    """Клавиатура действий для одной конкретной даты регулярного события."""
    builder = InlineKeyboardBuilder()
    orig_code = orig_date.strftime("%Y%m%d")
    date_short = orig_date.strftime("%d.%m")

    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_eso_change_time"].format(date_short=date_short),
            callback_data=EventScheduleOverrideAction(
                action="time", scope=scope, target_id=target_id,
                event_id=event_id, orig_date=orig_code, week=week
            ).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_eso_move_datetime"],
            callback_data=EventScheduleOverrideAction(
                action="move", scope=scope, target_id=target_id,
                event_id=event_id, orig_date=orig_code, week=week
            ).pack(),
        )
    )
    if status != "cancelled":
        builder.row(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_eso_cancel_occ"],
                callback_data=EventScheduleOverrideAction(
                    action="cancel", scope=scope, target_id=target_id,
                    event_id=event_id, orig_date=orig_code, week=week
                ).pack(),
            )
        )
    if status in ("rescheduled", "cancelled"):
        builder.row(
            InlineKeyboardButton(
                text=LEXICON_RU["btn_eso_restore_occ"],
                callback_data=EventScheduleOverrideAction(
                    action="restore", scope=scope, target_id=target_id,
                    event_id=event_id, orig_date=orig_code, week=week
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_eso_back_to_list"],
            callback_data=EventScheduleOverrideAction(
                action="list", scope=scope, target_id=target_id,
                event_id=target_id if scope == "ev" else 0, week=week
            ).pack(),
        )
    )
    return builder.as_markup()

def get_weekday_keyboard(selected_weekdays: list[int] = None) -> InlineKeyboardMarkup:
    """Создает клавиатуру для множественного выбора дней недели."""
    if selected_weekdays is None:
        selected_weekdays = []

    builder = InlineKeyboardBuilder()
    weekdays = {"Пн": 0, "Вт": 1, "Ср": 2, "Чт": 3, "Пт": 4, "Сб": 5, "Вс": 6}

    buttons = []
    for day_label, idx in weekdays.items():
        text = f"✅ {day_label}" if idx in selected_weekdays else day_label
        buttons.append(InlineKeyboardButton(text=text, callback_data=EventCreationAction(action="toggle_weekday", weekday=idx).pack()))

    builder.row(*buttons)

    if selected_weekdays:
        builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_done_confirm"], callback_data=EventCreationAction(action="confirm_weekdays").pack()))

    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()))
    return builder.as_markup()

async def get_settings_keyboard() -> InlineKeyboardMarkup:
    """Компактное главное меню настроек: Финансы, Рассылки, Шаблоны, Топики, Опции."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💰 Финансы", callback_data=SettingsAction(action="menu_finance").pack()),
        InlineKeyboardButton(text="📣 Рассылки", callback_data=SettingsAction(action="menu_broadcasts").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_templates"], callback_data=SettingsAction(action="menu_templates").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_topics"], callback_data=SettingsAction(action="menu_topics").pack()),
    )
    builder.row(
        InlineKeyboardButton(text="⚙️ Опции", callback_data=SettingsAction(action="menu_options").pack()),
    )
    return builder.as_markup()


def get_finance_settings_keyboard() -> InlineKeyboardMarkup:
    """Подменю «💰 Финансы»: демерредж, курс, welcome-бонус, источник бонусов, поощрения."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_demurrage"], callback_data=SettingsAction(action="menu_demurrage").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_exchange_rate"], callback_data=SettingsAction(action="set_exchange_rate").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_welcome_bonus"], callback_data=SettingsAction(action="set_welcome_bonus").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_bonus_source"], callback_data=SettingsAction(action="menu_bonus_source").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_tag_rules"], callback_data=SettingsAction(action="menu_tag_rules").pack()),
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="back_to_settings").pack()))
    return builder.as_markup()


async def get_options_settings_keyboard() -> InlineKeyboardMarkup:
    """Подменю «⚙️ Опции»: переключатели режимов (инвайты, предоплата и будущие флаги)."""
    from app.database import db
    builder = InlineKeyboardBuilder()

    closed_flag = str(await db.get_setting("closed_club_enabled", "1")).strip().lower()
    is_closed = closed_flag in ("1", "true", "yes")
    closed_btn_text = LEXICON_RU["btn_closed_club_on"] if is_closed else LEXICON_RU["btn_closed_club_off"]
    builder.row(
        InlineKeyboardButton(
            text=closed_btn_text,
            callback_data=SettingsAction(action="toggle_closed_club", enabled=not is_closed).pack(),
        )
    )

    prepay_flag = str(await db.get_setting("prepayment_enabled", "0")).strip().lower()
    is_prepay_on = prepay_flag in ("1", "true", "yes")
    prepay_btn_text = LEXICON_RU["btn_prepayment_on"] if is_prepay_on else LEXICON_RU["btn_prepayment_off"]
    builder.row(
        InlineKeyboardButton(
            text=prepay_btn_text,
            callback_data=SettingsAction(action="toggle_prepayment", enabled=not is_prepay_on).pack(),
        )
    )

    menu_photo_id = (await db.get_setting("main_menu_photo_id", "") or "").strip()
    if menu_photo_id:
        builder.row(
            InlineKeyboardButton(
                text="🖼 Заменить обложку меню",
                callback_data=SettingsAction(action="set_main_menu_photo").pack(),
            ),
            InlineKeyboardButton(
                text="🗑 Убрать обложку",
                callback_data=SettingsAction(action="del_main_menu_photo").pack(),
            ),
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text="🖼 Обложка главного меню",
                callback_data=SettingsAction(action="set_main_menu_photo").pack(),
            )
        )

    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="back_to_settings").pack()))
    return builder.as_markup()


def get_broadcasts_settings_keyboard(
    digest_enabled: bool = False,
    weekday_label: str = "Пн",
    time_label: str = "09:00",
) -> InlineKeyboardMarkup:
    """Подменю «📣 Рассылки»: рассылка всем / по активностям + еженедельная афиша событий."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✉️ Новая рассылка (всем / по активностям)",
            callback_data=SettingsAction(action="menu_bc_picker").pack(),
        )
    )
    toggle_label = (
        "🔔 Авто-афиша событий: ВКЛ"
        if digest_enabled
        else "🔕 Авто-афиша событий: ВЫКЛ"
    )
    builder.row(
        InlineKeyboardButton(
            text=toggle_label,
            callback_data=SettingsAction(action="toggle_events_digest", enabled=not digest_enabled).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=f"🗓 День и время афиши: {weekday_label}, {time_label} МСК",
            callback_data=SettingsAction(action="menu_digest_schedule").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🚀 Опубликовать афишу сейчас",
            callback_data=SettingsAction(action="post_digest_now").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_edit_digest_template"],
            callback_data=SettingsAction(action="edit_digest_template").pack(),
        )
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="back_to_settings").pack()))
    return builder.as_markup()


def get_broadcast_picker_keyboard(
    activities: list,
    selected_ids: set,
    select_all: bool,
    recipient_count: int,
) -> InlineKeyboardMarkup:
    """Клавиатура выбора получателей рассылки: все пользователи или одна/несколько активностей."""
    builder = InlineKeyboardBuilder()
    all_mark = "✅ " if select_all else "⬜ "
    builder.row(
        InlineKeyboardButton(
            text=f"{all_mark}👥 Всем пользователям бота",
            callback_data=SettingsAction(action="bc_all").pack(),
        )
    )
    for act in activities:
        aid = int(act["id"])
        is_sel = (not select_all) and (aid in selected_ids)
        mark = "✅ " if is_sel else "⬜ "
        name = str(act["name"])
        if len(name) > 36:
            name = name[:33] + "…"
        builder.row(
            InlineKeyboardButton(
                text=f"{mark}{name}",
                callback_data=SettingsAction(action=f"bc_act_{aid}").pack(),
            )
        )
    if select_all or selected_ids:
        builder.row(
            InlineKeyboardButton(
                text=f"➡️ Далее ({recipient_count} чел.)",
                callback_data=SettingsAction(action="bc_next").pack(),
            )
        )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_broadcasts").pack()))
    return builder.as_markup()


def get_templates_settings_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру подменю «📝 Шаблоны сообщений»."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_welcome_bot"], callback_data=SettingsAction(action="edit_welcome_bot").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_menu_welcome_group"], callback_data=SettingsAction(action="edit_welcome_group").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_reminder"], callback_data=SettingsAction(action="edit_reminder").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_start_reminder"], callback_data=SettingsAction(action="edit_start_reminder").pack()),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_digest_template"], callback_data=SettingsAction(action="edit_digest_template").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_edit_invite_template"], callback_data=SettingsAction(action="edit_invite_template").pack()),
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="back_to_settings").pack()))
    return builder.as_markup()


def get_bonus_source_settings_keyboard(current_mode: str = "stepwise") -> InlineKeyboardMarkup:
    """Клавиатура 3-позиционного переключателя источника велком-бонусов и наград за теги."""
    mode = (current_mode or "stepwise").strip().lower()
    if mode == "monarch":
        mode = "treasury"
    builder = InlineKeyboardBuilder()
    options = [
        ("treasury", "👑 Сразу из Игровой казны"),
        ("fund", "🏛 Только из Общего фонда (id=0)"),
        ("stepwise", "🔄 Ступенчато: Фонд → Игровая казна"),
    ]
    for key, label in options:
        mark = "✅ " if mode == key else ""
        builder.row(
            InlineKeyboardButton(
                text=f"{mark}{label}",
                callback_data=SettingsAction(action=f"set_bonus_source_{key}").pack(),
            )
        )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_finance").pack()))
    return builder.as_markup()


def get_topics_settings_keyboard(
    digest_enabled: bool = False,
    weekday_label: str = "Пн",
    time_label: str = "09:00",
) -> InlineKeyboardMarkup:
    """Создает клавиатуру привязки/сброса топиков группы (афиша и расписание перенесены в «📣 Рассылки»)."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="❌ Сбросить топик Маркета",
            callback_data=SettingsAction(action="reset_market_thread").pack(),
        ),
        InlineKeyboardButton(
            text="❌ Сбросить топик Афиши",
            callback_data=SettingsAction(action="reset_digest_thread").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="❌ Сбросить топик Знакомства",
            callback_data=SettingsAction(action="reset_welcome_thread").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="📣 Перейти в «Рассылки» (расписание афиши)",
            callback_data=SettingsAction(action="menu_broadcasts").pack(),
        )
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="back_to_settings").pack()))
    return builder.as_markup()


def get_digest_schedule_keyboard(current_weekday: int = 0) -> InlineKeyboardMarkup:
    """Создает клавиатуру выбора дня недели и времени публикации еженедельной афиши."""
    weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    builder = InlineKeyboardBuilder()
    day_buttons = []
    for idx, label in enumerate(weekdays):
        prefix = "✅ " if idx == current_weekday else ""
        day_buttons.append(
            InlineKeyboardButton(
                text=f"{prefix}{label}",
                callback_data=SettingsAction(action=f"set_digest_day_{idx}").pack(),
            )
        )
    builder.row(*day_buttons[:4])
    builder.row(*day_buttons[4:])
    builder.row(
        InlineKeyboardButton(text="🕘 09:00", callback_data=SettingsAction(action="set_digest_time_0900").pack()),
        InlineKeyboardButton(text="🕛 12:00", callback_data=SettingsAction(action="set_digest_time_1200").pack()),
        InlineKeyboardButton(text="🕕 18:00", callback_data=SettingsAction(action="set_digest_time_1800").pack()),
        InlineKeyboardButton(text="🕗 20:00", callback_data=SettingsAction(action="set_digest_time_2000").pack()),
    )
    builder.row(
        InlineKeyboardButton(
            text="⌨️ Ввести своё время (ЧЧ:ММ)",
            callback_data=SettingsAction(action="prompt_digest_time").pack(),
        )
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_broadcasts").pack()))
    return builder.as_markup()

async def get_demurrage_settings_keyboard(is_enabled: bool) -> InlineKeyboardMarkup:
    """Создает клавиатуру подменю демерреджа."""
    builder = InlineKeyboardBuilder()
    if is_enabled:
        toggle_text = LEXICON_RU["btn_demurrage_on"]
        toggle_callback = SettingsAction(action="toggle_demurrage", enabled=False).pack()
    else:
        toggle_text = LEXICON_RU["btn_demurrage_off"]
        toggle_callback = SettingsAction(action="toggle_demurrage", enabled=True).pack()

    builder.row(
        InlineKeyboardButton(text=toggle_text, callback_data=toggle_callback),
        InlineKeyboardButton(text=LEXICON_RU["btn_demurrage_rate"], callback_data=SettingsAction(action="set_demurrage_rate").pack())
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_finance").pack()))
    return builder.as_markup()



def get_welcome_group_prompt_keyboard(
    is_enabled: bool,
    setting_action: str = None,
    back_action: str = "menu_templates",
    delete_minutes: int = 0,
) -> InlineKeyboardMarkup:
    """Клавиатура для вложенного промпта редактирования текста группы и таймера автоудаления."""
    builder = InlineKeyboardBuilder()
    if is_enabled:
        toggle_text = LEXICON_RU["btn_welcome_group_on"]
        toggle_callback = SettingsAction(action="toggle_welcome_group", enabled=False).pack()
    else:
        toggle_text = LEXICON_RU["btn_welcome_group_off"]
        toggle_callback = SettingsAction(action="toggle_welcome_group", enabled=True).pack()

    builder.row(InlineKeyboardButton(text=toggle_text, callback_data=toggle_callback))
    presets = [(0, "0м (выкл)"), (1, "1м"), (5, "5м"), (15, "15м")]
    preset_btns = []
    for mins, label in presets:
        prefix = "✅ " if delete_minutes == mins else ""
        preset_btns.append(
            InlineKeyboardButton(
                text=f"{prefix}{label}",
                callback_data=SettingsAction(action=f"set_welcome_del_{mins}").pack(),
            )
        )
    custom_prefix = "✅ " if delete_minutes not in (0, 1, 5, 15) else ""
    custom_label = f"{custom_prefix}⌨️ {delete_minutes}м" if delete_minutes not in (0, 1, 5, 15) else "⌨️ Своё"
    preset_btns.append(
        InlineKeyboardButton(
            text=custom_label,
            callback_data=SettingsAction(action="prompt_welcome_del").pack(),
        )
    )
    builder.row(*preset_btns)
    if setting_action:
        builder.row(InlineKeyboardButton(text="🔄 Восстановить по умолчанию", callback_data=SettingsAction(action=f"reset_{setting_action}").pack()))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action=back_action).pack()))
    return builder.as_markup()


def get_offer_type_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура выбора типа объявления: Предложение или Запрос."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_offer_type_offer"], callback_data="offer_type:offer"),
        InlineKeyboardButton(text=LEXICON_RU["btn_offer_type_request"], callback_data="offer_type:request"),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()),
    )
    return builder.as_markup()


def get_request_budget_skip_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура выбора бюджета «По договорённости» при создании запроса."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_request_budget"], callback_data="offer_req_budget_zero"),
    )
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()),
    )
    return builder.as_markup()


def get_offer_group_keyboard(
    offer_id: int,
    price,
    offer_type: str = "offer",
    reviews_url: str | None = None,
    reviews_count: int = 0,
    profile_url: str | None = None,
    seller_reviews_count: int = 0,
) -> InlineKeyboardMarkup:
    """Создает клавиатуру для объявления в группе (включая ссылки на отзывы и профиль продавца)."""
    from app.config import CURRENCY_SYMBOL
    from app.utils import format_amount
    from decimal import Decimal
    price_dec = Decimal(str(price or 0))
    price_str = format_amount(price_dec)
    builder = InlineKeyboardBuilder()
    if offer_type == "request":
        if price_dec > 0:
            btn_text = LEXICON_RU["btn_respond_request_price"].format(price=price_str, currency_symbol=CURRENCY_SYMBOL)
        else:
            btn_text = LEXICON_RU["btn_respond_request"]
        builder.row(InlineKeyboardButton(text=btn_text, callback_data=OfferAction(action="respond", offer_id=offer_id).pack()))
    else:
        btn_text = LEXICON_RU["btn_buy_offer"].format(price=price_str, currency_symbol=CURRENCY_SYMBOL)
        builder.row(InlineKeyboardButton(text=btn_text, callback_data=OfferAction(action="buy", offer_id=offer_id).pack()))
    rep_btns = []
    if reviews_url and reviews_count > 0:
        rep_btns.append(InlineKeyboardButton(text=f"Отзывы ({reviews_count})", url=reviews_url))
    if profile_url:
        prof_label = f"Профиль и отзывы ({seller_reviews_count})" if (seller_reviews_count > 0 and not rep_btns) else "Профиль продавца"
        rep_btns.append(InlineKeyboardButton(text=prof_label, url=profile_url))
    if rep_btns:
        builder.row(*rep_btns)
    builder.row(
        InlineKeyboardButton(text="✏️ Изменить", callback_data=OfferAction(action="edit", offer_id=offer_id).pack()),
        InlineKeyboardButton(text="❌ Снять с публикации", callback_data=OfferAction(action="cancel", offer_id=offer_id).pack()),
    )
    return builder.as_markup()


def get_sold_offer_group_keyboard(
    profile_url: str | None = None,
    seller_reviews_count: int = 0,
    reviews_url: str | None = None,
    reviews_count: int = 0,
) -> InlineKeyboardMarkup | None:
    """Клавиатура на проданном лоте: оставляет кнопки отзывов этого лота и профиля продавца."""
    btns = []
    if reviews_url and reviews_count > 0:
        btns.append(InlineKeyboardButton(text=f"Отзывы ({reviews_count})", url=reviews_url))
    if profile_url:
        label = (
            f"Профиль и отзывы ({seller_reviews_count})"
            if (seller_reviews_count > 0 and not btns)
            else "Профиль продавца"
        )
        btns.append(InlineKeyboardButton(text=label, url=profile_url))
    if not btns:
        return None
    builder = InlineKeyboardBuilder()
    builder.row(*btns)
    return builder.as_markup()


def get_review_group_keyboard(offer_url: str | None = None, profile_url: str | None = None) -> InlineKeyboardMarkup | None:
    """Кнопки под опубликованным отзывом в топике фидбэков."""
    btns = []
    if offer_url:
        btns.append(InlineKeyboardButton(text="К товару", url=offer_url))
    if profile_url:
        btns.append(InlineKeyboardButton(text="Профиль продавца", url=profile_url))
    if not btns:
        return None
    builder = InlineKeyboardBuilder()
    builder.row(*btns)
    return builder.as_markup()


def get_profile_card_keyboard(user_id: int, page: int, total_pages: int) -> InlineKeyboardMarkup:
    """Пагинация отзывов в публичной карточке участника."""
    builder = InlineKeyboardBuilder()
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="← Назад", callback_data=ReputationAction(action="profile", target_id=user_id, page=page - 1).pack()))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="Далее →", callback_data=ReputationAction(action="profile", target_id=user_id, page=page + 1).pack()))
        if nav:
            builder.row(*nav)
    builder.row(InlineKeyboardButton(text="В главное меню", callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()


def get_offer_reviews_keyboard(
    offer_id: int,
    seller_id: int | None,
    page: int,
    total_pages: int,
    offer_url: str | None = None,
) -> InlineKeyboardMarkup:
    """Пагинация отзывов о конкретном товаре + переход в профиль продавца."""
    builder = InlineKeyboardBuilder()
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="← Назад", callback_data=ReputationAction(action="offer_revs", target_id=offer_id, page=page - 1).pack()))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="Далее →", callback_data=ReputationAction(action="offer_revs", target_id=offer_id, page=page + 1).pack()))
        if nav:
            builder.row(*nav)
    extra = []
    if offer_url:
        extra.append(InlineKeyboardButton(text="К посту товара", url=offer_url))
    if seller_id:
        extra.append(InlineKeyboardButton(text="Все отзывы о продавце", callback_data=ReputationAction(action="profile", target_id=seller_id, page=0).pack()))
    if extra:
        builder.row(*extra)
    builder.row(InlineKeyboardButton(text="В главное меню", callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()


def get_cancel_dialog_keyboard() -> InlineKeyboardMarkup:
    """Создает компактную клавиатуру с кнопкой Отмена для пошаговых FSM-диалогов."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()))
    return builder.as_markup()


def get_offer_confirm_keyboard(offer_id: int) -> InlineKeyboardMarkup:
    """Создает клавиатуру для подтверждения публикации объявления."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_publish"], callback_data=OfferAction(action="publish", offer_id=offer_id).pack()),
        InlineKeyboardButton(text="✏️ Изменить", callback_data=OfferAction(action="edit_draft", offer_id=offer_id).pack()),
    )
    builder.row(
        InlineKeyboardButton(text="🗑 Удалить черновик", callback_data=GeneralAction(action="cancel_dialog").pack()),
    )
    return builder.as_markup()


def get_offer_draft_edit_keyboard(offer_type: str = "offer") -> InlineKeyboardMarkup:
    """Клавиатура выбора поля для редактирования черновика объявления перед публикацией."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📝 Название", callback_data="offer_draft_edit:title"),
        InlineKeyboardButton(text="📄 Описание", callback_data="offer_draft_edit:description"),
    )
    builder.row(
        InlineKeyboardButton(text="💰 Цена", callback_data="offer_draft_edit:price"),
        InlineKeyboardButton(text="📦 Количество", callback_data="offer_draft_edit:quantity"),
    )
    builder.row(
        InlineKeyboardButton(text="⏳ Срок (дней)", callback_data="offer_draft_edit:duration_days"),
        InlineKeyboardButton(text="📷 Фото", callback_data="offer_draft_edit:photo"),
    )
    if offer_type != "request":
        builder.row(
            InlineKeyboardButton(text="🔗 Скрытая ссылка после покупки", callback_data="offer_draft_edit:delivery_link"),
        )
    builder.row(
        InlineKeyboardButton(text="⬅️ К предпросмотру", callback_data="offer_draft_edit:back"),
    )
    return builder.as_markup()


def get_offer_live_edit_keyboard(offer_id: int, offer_type: str = "offer") -> InlineKeyboardMarkup:
    """Клавиатура выбора поля для редактирования уже опубликованного объявления."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📝 Название", callback_data=f"offer_live_edit:{offer_id}:title"),
        InlineKeyboardButton(text="📄 Описание", callback_data=f"offer_live_edit:{offer_id}:description"),
    )
    builder.row(
        InlineKeyboardButton(text="💰 Цена", callback_data=f"offer_live_edit:{offer_id}:price"),
        InlineKeyboardButton(text="📦 Количество", callback_data=f"offer_live_edit:{offer_id}:quantity"),
    )
    if offer_type != "request":
        builder.row(
            InlineKeyboardButton(text="⏳ Срок (дней)", callback_data=f"offer_live_edit:{offer_id}:duration_days"),
            InlineKeyboardButton(text="🔗 Ссылка после покупки", callback_data=f"offer_live_edit:{offer_id}:delivery_link"),
        )
        builder.row(
            InlineKeyboardButton(text="✅ Готово", callback_data=f"offer_live_edit:{offer_id}:done"),
        )
    else:
        builder.row(
            InlineKeyboardButton(text="⏳ Срок (дней)", callback_data=f"offer_live_edit:{offer_id}:duration_days"),
            InlineKeyboardButton(text="✅ Готово", callback_data=f"offer_live_edit:{offer_id}:done"),
        )
    return builder.as_markup()


def get_offer_photo_skip_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для пропуска шага отправки фото."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_photo"], callback_data=GeneralAction(action="skip_photo").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()


def get_offer_desc_skip_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для пропуска шага описания."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_desc"], callback_data=GeneralAction(action="skip_desc").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()


def get_offer_quantity_skip_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для пропуска шага количества."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_quantity"], callback_data=GeneralAction(action="skip_quantity").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()


def get_offer_duration_skip_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для пропуска шага срока актуальности."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_duration"], callback_data=GeneralAction(action="skip_duration").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()


def get_offer_delivery_link_skip_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру для пропуска шага скрытой ссылки / доступа."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=LEXICON_RU["btn_skip_delivery_link"], callback_data=GeneralAction(action="skip_delivery_link").pack()),
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    )
    return builder.as_markup()


def get_status_keyboard(dashboard_url: str = None) -> InlineKeyboardMarkup:
    """Создает клавиатуру для сообщения о статусе системы."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔄 Обновить статус", callback_data=GeneralAction(action="refresh_status").pack())
    )
    if dashboard_url:
        builder.row(
            InlineKeyboardButton(text="🌐 Открыть веб-дашборд", url=dashboard_url)
        )
    return builder.as_markup()


def get_event_access_mode_keyboard() -> InlineKeyboardMarkup:
    """Создает клавиатуру выбора режима доступа к событию (только по подписке или открыто разово)."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_event_access_sub_only"],
            callback_data=EventCreationAction(action="set_access", allow_single=0).pack()
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_event_access_open_single"],
            callback_data=EventCreationAction(action="set_access", allow_single=1).pack()
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=LEXICON_RU["btn_cancel"],
            callback_data=GeneralAction(action="cancel_dialog").pack()
        )
    )
    return builder.as_markup()


def get_user_help_keyboard(active_section: str = "help_user_main", is_admin: bool = False) -> InlineKeyboardMarkup:
    """Создает модульную клавиатуру для пользовательской справки (/help)."""
    builder = InlineKeyboardBuilder()
    main_mark = "• " if active_section == "help_user_main" else ""
    builder.row(
        InlineKeyboardButton(
            text=f"{main_mark}📖 Главная",
            callback_data=HelpAction(section="help_user_main").pack()
        )
    )
    grid_items = [
        ("help_user_economy", "💡 Орфы и Демерредж"),
        ("help_user_activities", "🎨 Активности и События"),
        ("help_user_rewards", "🎁 Игромаркет"),
        ("help_user_commands", "📦 Все команды"),
    ]
    btns = []
    for key, label in grid_items:
        mark = "• " if active_section == key else ""
        btns.append(InlineKeyboardButton(text=f"{mark}{label}", callback_data=HelpAction(section=key).pack()))
    builder.row(btns[0], btns[1])
    builder.row(btns[2], btns[3])
    if is_admin:
        builder.row(
            InlineKeyboardButton(
                text="🔐 Справка админа (/gide)",
                callback_data=HelpAction(section="help_admin_main").pack()
            )
        )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_menu"], callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()


def get_admin_help_keyboard(active_section: str = "help_admin_main") -> InlineKeyboardMarkup:
    """Создает модульную клавиатуру для справки администратора (/gide)."""
    builder = InlineKeyboardBuilder()
    main_mark = "• " if active_section == "help_admin_main" else ""
    builder.row(
        InlineKeyboardButton(
            text=f"{main_mark}🔐 Устройство бота (Главная)",
            callback_data=HelpAction(section="help_admin_main").pack()
        )
    )
    admin_items = [
        ("help_admin_treasury", "🏛 Казна и Фонд (ID=0)"),
        ("help_admin_activities", "📅 Активности и События"),
        ("help_admin_settings", "⚙️ Автоматика и Бонусы"),
        ("help_admin_commands", "📦 Все команды"),
    ]
    btns = []
    for key, label in admin_items:
        mark = "• " if active_section == key else ""
        btns.append(InlineKeyboardButton(text=f"{mark}{label}", callback_data=HelpAction(section=key).pack()))
    builder.row(btns[0], btns[1])
    builder.row(btns[2], btns[3])
    builder.row(
        InlineKeyboardButton(
            text="⬅️ К справке участника (/help)",
            callback_data=HelpAction(section="help_user_main").pack()
        )
    )
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back_to_menu"], callback_data=GeneralAction(action="main_menu").pack()))
    return builder.as_markup()


def get_persistent_bottom_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """
    Создаёт постоянную компактную клавиатуру внизу под строкой ввода (в 1 клик)
    для обычных пользователей: одна кнопка «🏠 Главное меню».
    Для администраторов нижние кнопки не используются (у них активно меню команд /).
    """
    rows = [
        [KeyboardButton(text="🏠 Главное меню")],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
    )


def get_pending_deals_keyboard(deals: list[dict]) -> InlineKeyboardMarkup:
    """Список кнопок «🔗 Открыть доступ» (если есть ссылка) и «✅ Получено» для каждой незакрытой покупки."""
    from app.services.offer_delivery import build_delivery_button_url
    builder = InlineKeyboardBuilder()
    for d in deals:
        raw_title = (d.get("title") or "Товар").strip()
        short_title = raw_title if len(raw_title) <= 28 else raw_title[:25] + "..."
        delivery_url = build_delivery_button_url(d.get("delivery_link"))
        if delivery_url:
            builder.row(
                InlineKeyboardButton(
                    text=f"🔗 Открыть доступ: «{short_title}»",
                    url=delivery_url,
                )
            )
        builder.row(
            InlineKeyboardButton(
                text=f"✅ Получено: «{short_title}»",
                callback_data=DealAction(action="done", tx_id=int(d["id"])).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ В главное меню",
            callback_data=GeneralAction(action="main_menu").pack(),
        )
    )
    return builder.as_markup()


def get_deal_confirm_button_keyboard(tx_id: int | None, delivery_url: str | None = None) -> InlineKeyboardMarkup:
    """Кнопки в уведомлении о покупке: ссылка на доступ (если есть) и «✅ Получено»."""
    builder = InlineKeyboardBuilder()
    if delivery_url:
        builder.row(
            InlineKeyboardButton(
                text="🔗 Открыть ссылку",
                url=delivery_url,
            )
        )
    if tx_id is not None:
        builder.row(
            InlineKeyboardButton(
                text="✅ Получено",
                callback_data=DealAction(action="done", tx_id=int(tx_id)).pack(),
            )
        )
    return builder.as_markup()


def get_deal_done_keyboard(tx_id: int, reward_label: str | None = None) -> InlineKeyboardMarkup:
    """Кнопки после закрытия покупки: оставить отзыв (+бонус) или пропустить."""
    builder = InlineKeyboardBuilder()
    rev_text = f"📝 Оставить отзыв ({reward_label})" if reward_label else "📝 Оставить отзыв"
    builder.row(
        InlineKeyboardButton(
            text=rev_text,
            callback_data=DealAction(action="rev", tx_id=int(tx_id)).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⏭ Без отзыва",
            callback_data=DealAction(action="skip", tx_id=int(tx_id)).pack(),
        )
    )
    return builder.as_markup()


def get_deal_review_cancel_keyboard(tx_id: int) -> InlineKeyboardMarkup:
    """Кнопка отмены при вводе текста отзыва."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=DealAction(action="rev_cancel", tx_id=int(tx_id)).pack(),
        )
    )
    return builder.as_markup()

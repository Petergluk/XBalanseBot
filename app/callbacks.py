# XBalanseBot/app/callbacks.py
# v1.0.0
# 2025-08-29 04:15:00
"""
Модуль для определения фабрик CallbackData, используемых в боте.
CallbackData обеспечивает типобезопасный и структурированный способ
обработки данных, передаваемых через инлайн-кнопки, заменяя ручной
парсинг строк.

Версия 1.0.0:
- Инициализация модуля с фабриками CallbackData для всех основных сущностей:
  - `GeneralAction`: Для общих навигационных действий (меню, назад).
  - `ActivityAction`: Для действий, связанных с активностями (просмотр, подписка, редактирование).
  - `ActivityEditAction`: Для специфических действий редактирования активности.
  - `EventAction`: Для действий, связанных с событиями (просмотр, регистрация).
  - `EventEditAction`: Для специфических действий редактирования события.
  - `EventCreationAction`: Для шагов FSM создания события.
  - `SettingsAction`: Для действий в меню настроек.
  - `TransferAction`: Для подтверждения переводов.
"""
from aiogram.filters.callback_data import CallbackData
from typing import Optional
from datetime import date

class GeneralAction(CallbackData, prefix="gen"):
    """
    Общий колбэк для навигационных действий или простых универсальных команд.
    Пример: `action="main_menu"`, `action="back_to_activities"`, `action="cancel_dialog"`
    """
    action: str

class ActivityAction(CallbackData, prefix="act"):
    """
    Колбэк для действий, связанных с активностями.
    Пример: `action="view"`, `action="subscribe"`, `action="unsubscribe"`,
    `action="edit_menu"`, `action="create_event_for"`, `action="list_subscribers"`
    """
    action: str
    activity_id: int

class ActivityEditAction(CallbackData, prefix="act_edit"):
    """
    Колбэк для специфических действий редактирования активности.
    Пример: `action="name"`, `action="description"`, `action="delete_confirm"`,
    `action="delete_final"`
    """
    action: str
    activity_id: int
    field: Optional[str] = None # 'name', 'description'

class EventAction(CallbackData, prefix="evt"):
    """
    Колбэк для действий, связанных с событиями.
    Пример: `action="view"`, `action="register"`, `action="cancel"`,
    `action="edit_menu"`, `action="delete_confirm"`, `action="delete_final"`
    `target_date`: Используется для регистрации/отмены на конкретную дату
                   для регулярных событий (ISO-строка 'YYYY-MM-DD', т.к. aiogram 3
                   не сериализует datetime.date напрямую в CallbackData).
    """
    action: str
    event_id: int
    target_date: Optional[str] = None

class EventEditAction(CallbackData, prefix="evt_edit"):
    """
    Колбэк для специфических действий редактирования события.
    Пример: `action="name"`, `action="description"`, `action="schedule"`,
    `action="cost"`, `action="link"`, `action="reminder"`
    """
    action: str
    event_id: int

class EventCreationAction(CallbackData, prefix="evt_create"):
    """
    Колбэк для шагов FSM при создании события.
    Пример: `action="select_activity"`, `action="use_activity_desc"`,
    `action="set_type"`, `action="select_weekday"`, `action="toggle_weekday"`,
    `action="confirm_weekdays"`, `action="use_default_reminder"`, `action="confirm_create"`
    """
    action: str
    activity_id: Optional[int] = None # Используется при выборе активности или создании события для конкретной активности
    event_type: Optional[str] = None # Используется при установке типа события
    weekday: Optional[int] = None # Используется при выборе и переключении дня недели
    allow_single: Optional[int] = None # 0 = только по подписке, 1 = открыто для разового участия

class SettingsAction(CallbackData, prefix="set"):
    """
    Колбэк для меню настроек и связанных с ними действий.
    Пример: `action="view"`, `action="toggle_demurrage"`, `action="set_welcome_bonus"`,
    `action="demurrage_status"`, `action="back_to_settings"`
    """
    action: str
    enabled: Optional[bool] = None # Для переключения статуса демерреджа

class TransferAction(CallbackData, prefix="tx"):
    """
    Колбэк для подтверждения или отмены перевода средств.
    Пример: `action="confirm"`, `action="cancel"`
    """
    action: str

class ConfirmDeleteAction(CallbackData, prefix="del"):
    """
    Колбэк для подтверждения удаления сущностей.
    `item_type`: 'activity' или 'event'
    `item_id`: ID удаляемого объекта
    """
    item_type: str
    item_id: int


class OfferAction(CallbackData, prefix="off"):
    """
    Колбэк для действий с объявлениями маркетплейса.
    `action`: 'buy' (покупка), 'cancel' (отмена продавцом/админом)
    `offer_id`: ID объявления
    """
    action: str
    offer_id: int


class GraceCreditAction(CallbackData, prefix="grace"):
    """
    Колбэк для получения кредита доверия для оплаты конкретного события.
    """
    event_id: int


class HelpAction(CallbackData, prefix="hlp"):
    """
    Колбэк для переключения разделов модульной справки (/help и /gide).
    """
    section: str


class DonateAction(CallbackData, prefix="don"):
    """
    Колбэк для благодарности (доната орфами) автору поста в группе.
    `action`: 'start' (нажать «💝 Поблагодарить»), 'cancel' (отменить ввод суммы)
    `author_id`: Telegram ID автора поста (или отправителя при cancel)
    `post_id`: ID сообщения-поста в группе
    """
    action: str
    author_id: int
    post_id: int = 0

class EventScheduleOverrideAction(CallbackData, prefix="eso"):
    """
    Колбэк для разовых переносов и отмен отдельных дат регулярных событий.
    `action`: 'list', 'pick', 'time', 'move', 'cancel', 'restore'
    `scope`: 'ev' (одно событие) или 'act' (вся активность)
    `target_id`: event_id (при scope='ev') или activity_id (при scope='act')
    `event_id`: ID конкретного события
    `orig_date`: базовая дата занятия в формате 'YYYYMMDD'
    `week`: смещение 7-дневного окна (0 = ближайшая неделя, 1 = следующая и т.д.)
    """
    action: str
    scope: str = "ev"
    target_id: int = 0
    event_id: int = 0
    orig_date: str = ""
    week: int = 0

class PollAction(CallbackData, prefix="mj"):
    """
    Колбэк для независимого модуля голосований Majority Judgment.
    `action`: 'list', 'view', 'vote', 'opt', 'grade', 'res', 'voters',
              'pub', 'cls_ask', 'cls_yes', 'del_ask', 'del_yes',
              'new', 'skip_desc', 'anon', 'go', 'go_pub', 'cancel'
    """
    action: str
    poll_id: int = 0
    option_id: int = 0
    grade: int = 0
    page: int = 0


class DealAction(CallbackData, prefix="dl"):
    """
    Колбэк для закрытия полученных покупок и оставления отзывов.
    `action`: 'list', 'done', 'rev', 'rev_cancel', 'skip'
    `tx_id`: ID транзакции покупки (transactions.id)
    """
    action: str
    tx_id: int = 0


class ReputationAction(CallbackData, prefix="rep"):
    """
    Колбэк для публичной карточки участника и просмотра отзывов по лоту.
    `action`: 'profile' (target_id = users.id), 'offer_revs' (target_id = offers.id)
    """
    action: str
    target_id: int
    page: int = 0


class PrepayAction(CallbackData, prefix="pp"):
    """
    Колбэк для предоплаты (абонементы на активность и оплата события сразу).
    `action`: 'act_menu', 'act_ask', 'act_buy', 'evt_ask', 'evt_buy'
    `target_id`: activity_id (для act_*) или event_id (для evt_*)
    `count`: количество занятий в абонементе (4 / 8 / 12)
    `target_date`: дата события YYYYMMDD (для evt_*)
    """
    action: str
    target_id: int
    count: int = 0
    target_date: str = ""

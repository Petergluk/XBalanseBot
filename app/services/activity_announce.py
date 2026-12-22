# app/services/activity_announce.py
"""Формирование и отправка анонсов новой активности (в ЛС всем и/или в топик афиши в группе)."""
import html
import logging
from typing import Optional

from app.services.media_cards import can_fit_caption

logger = logging.getLogger(__name__)

MAX_ANNOUNCE_EVENT_BUTTONS = 8
MAX_BUTTON_TEXT_LEN = 64


def format_activity_announce_text(
    activity_name: str,
    description: Optional[str] = None,
    intro_text: Optional[str] = None,
) -> str:
    """Формирует текст анонса активности (опциональная подводка + заголовок + описание)."""
    parts: list[str] = []
    clean_intro = (intro_text or "").strip()
    if clean_intro:
        parts.append(html.escape(clean_intro))
    clean_name = html.escape((activity_name or "Активность").strip())
    parts.append(f"<b>{clean_name}</b>")
    clean_desc = (description or "").strip()
    if clean_desc:
        parts.append(clean_desc)
    return "\n\n".join(parts)


def build_announce_event_button_label(event_name: str, weekday_label: str, time_str: str) -> str:
    """Форматирует подпись кнопки события внутри анонса (например: «Понедельник, Практика Валяния в 08:30»)."""
    name = (event_name or "Событие").strip()
    if weekday_label and time_str:
        label = f"{weekday_label}, {name} в {time_str}"
    elif time_str:
        label = f"{name} в {time_str}"
    else:
        label = name
    if len(label) > MAX_BUTTON_TEXT_LEN:
        return label[: MAX_BUTTON_TEXT_LEN - 1].rstrip() + "…"
    return label


def build_activity_announce_dm_rows(
    activity_id: int,
    event_entries: list[dict],
    *,
    include_subscribe: bool = True,
) -> list[list[dict]]:
    """Чистая структура кнопок анонса для ЛС (удобно тестировать без aiogram)."""
    rows: list[list[dict]] = []
    for ev in event_entries[:MAX_ANNOUNCE_EVENT_BUTTONS]:
        rows.append([{"text": ev["label"], "kind": "event", "event_id": int(ev["id"])}])
    if include_subscribe and activity_id != 1:
        rows.append([{"text": "🔔 Подписаться на активность", "kind": "subscribe", "activity_id": int(activity_id)}])
    rows.append([{"text": "Открыть активность", "kind": "view", "activity_id": int(activity_id)}])
    return rows


def build_activity_announce_group_rows(
    activity_id: int,
    event_entries: list[dict],
    bot_username: str,
    *,
    include_subscribe: bool = True,
) -> list[list[dict]]:
    """Чистая структура deep-link кнопок анонса для группы."""
    clean_bot = (bot_username or "").lstrip("@").strip()
    rows: list[list[dict]] = []
    for ev in event_entries[:MAX_ANNOUNCE_EVENT_BUTTONS]:
        rows.append([{"text": ev["label"], "url": f"https://t.me/{clean_bot}?start=event_{int(ev['id'])}"}])
    if include_subscribe and activity_id != 1:
        rows.append([{"text": "🔔 Подписаться на активность", "url": f"https://t.me/{clean_bot}?start=sub_act_{int(activity_id)}"}])
    rows.append([{"text": "Открыть активность", "url": f"https://t.me/{clean_bot}?start=act_{int(activity_id)}"}])
    return rows


def build_announce_admin_rows(
    activity_id: int,
    users_count: int,
    *,
    has_intro: bool = False,
) -> list[list[dict]]:
    """Чистая структура кнопок панели отправки анонса для администратора."""
    aid = int(activity_id)
    rows: list[list[dict]] = [
        [{"text": f"👥 В ЛС всем ({users_count})", "action": "ann_dm_all", "activity_id": aid}],
        [{"text": "📢 В группу (топик афиши)", "action": "ann_grp", "activity_id": aid}],
        [{"text": "🚀 И в группу, и в ЛС всем", "action": "ann_both", "activity_id": aid}],
    ]
    if has_intro:
        rows.append([
            {"text": "✏️ Изменить подводку", "action": "ann_intro", "activity_id": aid},
            {"text": "🗑 Убрать подводку", "action": "ann_clear_intro", "activity_id": aid},
        ])
    else:
        rows.append([{"text": "✏️ Добавить подводку", "action": "ann_intro", "activity_id": aid}])
    rows.append([{"text": "❌ Отмена", "action": "ann_cancel", "activity_id": aid}])
    return rows


def build_activity_announce_dm_keyboard(
    activity_id: int,
    event_entries: list[dict],
    *,
    include_subscribe: bool = True,
):
    """Клавиатура анонса для ЛС: кнопки событий, прямая подписка и переход к карточке активности."""
    from aiogram.types import InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from app.callbacks import ActivityAction, EventAction

    builder = InlineKeyboardBuilder()
    for row in build_activity_announce_dm_rows(activity_id, event_entries, include_subscribe=include_subscribe):
        buttons = []
        for item in row:
            if item["kind"] == "event":
                cb = EventAction(action="view_in_activity", event_id=item["event_id"]).pack()
            elif item["kind"] == "subscribe":
                cb = ActivityAction(action="subscribe", activity_id=item["activity_id"]).pack()
            else:
                cb = ActivityAction(action="view", activity_id=item["activity_id"]).pack()
            buttons.append(InlineKeyboardButton(text=item["text"], callback_data=cb))
        builder.row(*buttons)
    return builder.as_markup()


def build_activity_announce_group_keyboard(
    activity_id: int,
    event_entries: list[dict],
    bot_username: str,
    *,
    include_subscribe: bool = True,
):
    """Клавиатура анонса для группы: deep-link кнопки, чтобы каждый участник мог открыть и подписаться."""
    from aiogram.types import InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    for row in build_activity_announce_group_rows(
        activity_id,
        event_entries,
        bot_username=bot_username,
        include_subscribe=include_subscribe,
    ):
        builder.row(*[InlineKeyboardButton(text=item["text"], url=item["url"]) for item in row])
    return builder.as_markup()


def build_announce_admin_keyboard(
    activity_id: int,
    users_count: int,
    *,
    has_intro: bool = False,
):
    """Панель управления отправкой анонса для администратора."""
    from aiogram.types import InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from app.callbacks import ActivityAction

    builder = InlineKeyboardBuilder()
    for row in build_announce_admin_rows(activity_id, users_count, has_intro=has_intro):
        builder.row(*[
            InlineKeyboardButton(
                text=item["text"],
                callback_data=ActivityAction(action=item["action"], activity_id=item["activity_id"]).pack(),
            )
            for item in row
        ])
    return builder.as_markup()


async def send_activity_announce_message(
    bot,
    chat_id: int | str,
    text: str,
    reply_markup,
    *,
    photo_id: Optional[str] = None,
    message_thread_id: Optional[int] = None,
    parse_mode: str = "HTML",
):
    """
    Отправляет карточку анонса: с обложкой, если photo_id задан и текст <= 1020 символов,
    иначе безопасно отправляет обычным текстовым сообщением.
    """
    from aiogram.exceptions import TelegramBadRequest

    kwargs = {}
    if message_thread_id is not None:
        kwargs["message_thread_id"] = message_thread_id

    if photo_id and can_fit_caption(text):
        try:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=photo_id,
                caption=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
                **kwargs,
            )
            return msg, True
        except TelegramBadRequest as e:
            logger.warning(f"Activity announce send_photo failed for chat {chat_id}, falling back to text: {e}")

    msg = await bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
        disable_web_page_preview=True,
        **kwargs,
    )
    return msg, False

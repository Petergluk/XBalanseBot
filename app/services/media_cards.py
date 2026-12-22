# app/services/media_cards.py
"""Помощники для безопасного показа карточек с обложкой (photo_id) и контроля лимита подписи 1024 символа."""
import html
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

TELEGRAM_CAPTION_LIMIT = 1024
CAPTION_SAFE_LIMIT = 1020

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def strip_html_tags(text: str) -> str:
    """Удаляет HTML-теги и декодирует сущности, чтобы оценить реальную длину текста в Telegram."""
    if not text:
        return ""
    without_tags = _HTML_TAG_RE.sub("", text)
    return html.unescape(without_tags)


def caption_plain_length(text: str) -> int:
    """Возвращает длину видимого текста (без HTML-тегов)."""
    return len(strip_html_tags(text))


def can_fit_caption(text: str, limit: int = CAPTION_SAFE_LIMIT) -> bool:
    """Проверяет, поместится ли текст в подпись к фото в Telegram."""
    return caption_plain_length(text) <= limit


def effective_event_photo_id(event: Optional[dict]) -> Optional[str]:
    """Возвращает собственное фото события, а если его нет — наследует фото родительской активности."""
    if not event:
        return None
    own = event.get("photo_id")
    if own:
        return str(own)
    inherited = event.get("activity_photo_id")
    return str(inherited) if inherited else None


def caption_overflow_warning(
    plain_len: int,
    limit: int = TELEGRAM_CAPTION_LIMIT,
    *,
    card_overhead: int = 0,
    sub_note_len: int = 0,
) -> str:
    """
    Текст предупреждения для администратора при превышении лимита подписи к фото.
    Если передан card_overhead > 0, отдельно показывает длину описания, служебных строк
    карточки и итоговую длину, чтобы число никогда не выглядело меньше лимита.
    """
    if card_overhead > 0:
        base_total = plain_len + card_overhead
        base_max_desc = max(0, CAPTION_SAFE_LIMIT - card_overhead)
        if base_total > CAPTION_SAFE_LIMIT:
            over = base_total - CAPTION_SAFE_LIMIT
            sub_hint = ""
            if sub_note_len > 0:
                sub_max_desc = max(0, CAPTION_SAFE_LIMIT - card_overhead - sub_note_len)
                sub_hint = (
                    f" Чтобы фото точно видели и подписанные участники "
                    f"(у них добавляется строка о подписке, ещё ~{sub_note_len} симв.), "
                    f"лучше сократить описание до <b>~{sub_max_desc}</b> симв."
                )
            return (
                f"⚠️ <b>Внимание:</b> описание занимает <b>{plain_len}</b> симв., "
                f"но карточка добавляет ещё <b>~{card_overhead}</b> симв. служебного текста "
                f"(название, заголовок событий, счётчик участников) — итого <b>~{base_total}</b> из {limit}. "
                f"Из-за лимита Telegram ({limit} симв.) обложка сейчас скрыта: "
                f"сократите описание минимум на <b>{over}</b> симв. (до <b>~{base_max_desc}</b> симв.).{sub_hint}"
            )
        if sub_note_len > 0 and base_total + sub_note_len > CAPTION_SAFE_LIMIT:
            sub_max_desc = max(0, CAPTION_SAFE_LIMIT - card_overhead - sub_note_len)
            sub_total = base_total + sub_note_len
            return (
                f"ℹ️ <b>На грани лимита:</b> для обычных участников карточка поместится "
                f"(<b>~{base_total}</b> из {limit} симв.), а вот у <b>подписанных участников</b> "
                f"добавится строка о подписке (+{sub_note_len} симв., итого <b>~{sub_total}</b>) — "
                f"для них карточка откроется без обложки. Чтобы фото было у всех, "
                f"сократите описание до <b>~{sub_max_desc}</b> симв."
            )
    return (
        f"⚠️ <b>Внимание:</b> текст карточки сейчас занимает <b>{plain_len}</b> из {limit} символов. "
        f"В Telegram подпись к картинке ограничена {limit} символами, поэтому пока карточка будет "
        f"открываться без обложки — сократите описание, чтобы фото снова отображалось."
    )


def _is_media_message(msg) -> bool:
    if msg is None:
        return False
    return bool(
        getattr(msg, "photo", None)
        or getattr(msg, "video", None)
        or getattr(msg, "document", None)
        or getattr(msg, "animation", None)
    )


async def safe_edit_or_replace_text(target, text: str, reply_markup=None, parse_mode: str = "HTML"):
    """
    Безопасно обновляет сообщение текстом:
    - если исходное сообщение содержит фото/медиа, удаляет его и отправляет новое текстовое;
    - если это обычный текст, редактирует его через edit_text.
    """
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import CallbackQuery

    if isinstance(target, CallbackQuery):
        msg = target.message
        if msg is None:
            return
        if _is_media_message(msg):
            try:
                await msg.delete()
            except Exception:
                pass
            await msg.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
            return
        try:
            await msg.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
        except TelegramBadRequest as e:
            err = str(e).lower()
            if "message is not modified" in err:
                return
            if "there is no text" in err or "message can't be edited" in err:
                try:
                    await msg.delete()
                except Exception:
                    pass
                await msg.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
            else:
                raise
    else:
        await target.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)


async def send_or_edit_media_card(
    target,
    text: str,
    reply_markup=None,
    photo_id: Optional[str] = None,
    parse_mode: str = "HTML",
):
    """
    Показывает карточку с обложкой, если задан photo_id и видимый текст <= 1020 символов.
    Если фото не задано или текст длиннее лимита — безопасно показывает текстовую карточку.
    """
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import CallbackQuery, InputMediaPhoto

    use_photo = bool(photo_id) and can_fit_caption(text)
    if not use_photo:
        if photo_id:
            logger.info(
                f"Card photo skipped: caption length {caption_plain_length(text)} exceeds {CAPTION_SAFE_LIMIT}"
            )
        await safe_edit_or_replace_text(target, text, reply_markup=reply_markup, parse_mode=parse_mode)
        return

    if isinstance(target, CallbackQuery):
        msg = target.message
        if msg is None:
            return
        if getattr(msg, "photo", None):
            try:
                await msg.edit_media(
                    media=InputMediaPhoto(media=photo_id, caption=text, parse_mode=parse_mode),
                    reply_markup=reply_markup,
                )
                return
            except TelegramBadRequest as e:
                err = str(e).lower()
                if "message is not modified" in err:
                    return
                logger.warning(f"Failed to edit_media on card, replacing message: {e}")
        try:
            await msg.delete()
        except Exception:
            pass
        try:
            await msg.answer_photo(
                photo=photo_id,
                caption=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
        except TelegramBadRequest as e:
            logger.warning(f"Failed to send card photo, falling back to text: {e}")
            await msg.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
    else:
        try:
            await target.answer_photo(
                photo=photo_id,
                caption=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
        except TelegramBadRequest as e:
            logger.warning(f"Failed to send card photo on Message, falling back to text: {e}")
            await target.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)

# XBalanseBot/app/handlers/offer_handlers.py
import logging
from decimal import Decimal, InvalidOperation
from typing import Optional
import html
import re
from html import escape
from aiogram.exceptions import TelegramBadRequest

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton

from app.config import CURRENCY_SYMBOL, MAIN_GROUP_ID
from app.database import db
from app.lexicon import LEXICON_RU
from app.callbacks import OfferAction, GeneralAction
from app.states import OfferCreationStates, OfferEditStates
from app.keyboards import (
    get_offer_type_keyboard,
    get_request_budget_skip_keyboard,
    get_offer_group_keyboard,
    get_offer_confirm_keyboard,
    get_offer_draft_edit_keyboard,
    get_offer_live_edit_keyboard,
    get_offer_photo_skip_keyboard,
    get_offer_desc_skip_keyboard,
    get_offer_quantity_skip_keyboard,
    get_offer_duration_skip_keyboard,
    get_offer_delivery_link_skip_keyboard,
    get_main_menu_keyboard,
    get_deal_confirm_button_keyboard,
    get_sold_offer_group_keyboard,
)
from app.utils import ensure_user_exists, get_user_balance, format_amount, add_message_ids_to_state, check_is_group_member, is_admin
from app.services.offer_delivery import (
    build_delivery_button_url,
    format_delivery_block_html,
    format_preview_delivery_note,
    normalize_delivery_link,
)

router = Router()
logger = logging.getLogger(__name__)

TELEGRAM_CAPTION_LIMIT = 1020


async def _get_offer_group_kb_with_rep(bot: Bot, offer_id: int, price, offer_type: str = "offer", seller_id: int | None = None):
    """Формирует клавиатуру объявления с актуальными кнопками «Отзывы (N)» и «Профиль продавца»."""
    reviews_url = None
    profile_url = None
    offer_reviews_count = 0
    seller_reviews_count = 0
    try:
        from app.handlers.deal_handlers import get_bot_username_cached
        bot_username = await get_bot_username_cached(bot)
        if bot_username:
            offer_reviews_count = await db.get_offer_reviews_count(int(offer_id))
            if offer_reviews_count > 0:
                reviews_url = f"https://t.me/{bot_username}?start=offer_rev_{int(offer_id)}"
            if seller_id:
                seller_reviews_count = await db.get_seller_reviews_count(int(seller_id))
                profile_url = f"https://t.me/{bot_username}?start=profile_{int(seller_id)}"
    except Exception as e:
        logger.debug(f"Could not attach reputation buttons for offer {offer_id}: {e}")
    return get_offer_group_keyboard(
        offer_id,
        price,
        offer_type=offer_type,
        reviews_url=reviews_url,
        reviews_count=offer_reviews_count,
        profile_url=profile_url,
        seller_reviews_count=seller_reviews_count,
    )


async def _get_sold_group_kb_with_rep(bot: Bot, seller_id: int | None, offer_id: int | None = None):
    """Кнопки отзывов по лоту и профиля продавца на проданном лоте."""
    if not seller_id and not offer_id:
        return None
    try:
        from app.handlers.deal_handlers import get_bot_username_cached
        bot_username = await get_bot_username_cached(bot)
        if bot_username:
            reviews_url = None
            offer_reviews_count = 0
            if offer_id:
                offer_reviews_count = await db.get_offer_reviews_count(int(offer_id))
                if offer_reviews_count > 0:
                    reviews_url = f"https://t.me/{bot_username}?start=offer_rev_{int(offer_id)}"
            profile_url = None
            seller_reviews_count = 0
            if seller_id:
                seller_reviews_count = await db.get_seller_reviews_count(int(seller_id))
                profile_url = f"https://t.me/{bot_username}?start=profile_{int(seller_id)}"
            return get_sold_offer_group_keyboard(
                profile_url=profile_url,
                seller_reviews_count=seller_reviews_count,
                reviews_url=reviews_url,
                reviews_count=offer_reviews_count,
            )
    except Exception as e:
        logger.debug(f"Could not build sold reputation keyboard for seller {seller_id}: {e}")
    return None


async def _refresh_seller_offer_keyboards(bot: Bot, seller_id: int, limit: int = 30) -> int:
    """Обновляет только inline-кнопки репутации на всех активных и проданных лотах продавца в группе."""
    import asyncio
    offers = await db.get_seller_offers_with_group_posts(int(seller_id), limit=limit)
    updated = 0
    for offer in offers:
        chat_id = offer.get("chat_id")
        message_id = offer.get("message_id")
        if not chat_id or not message_id:
            continue
        try:
            if offer.get("status") == "active":
                kb = await _get_offer_group_kb_with_rep(
                    bot,
                    offer["id"],
                    offer["price"],
                    offer_type=offer.get("offer_type") or "offer",
                    seller_id=seller_id,
                )
            else:
                kb = await _get_sold_group_kb_with_rep(bot, seller_id, offer_id=offer["id"])
            if kb is None:
                continue
            await bot.edit_message_reply_markup(
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=kb,
            )
            updated += 1
            await asyncio.sleep(0.05)
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                continue
            logger.debug(f"Could not refresh offer {offer.get('id')} markup: {e}")
        except Exception as e:
            logger.debug(f"Unexpected error refreshing offer {offer.get('id')} markup: {e}")
    return updated


_ALLOWED_TG_TAG_RE = re.compile(
    r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|blockquote|tg-spoiler|a)(?:\s+[^>]*)?>",
    re.IGNORECASE,
)
_BARE_AMP_RE = re.compile(r"&(?!(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);)")


def _plain_html_len(text: str) -> int:
    """Возвращает длину текста после рендера HTML-тегов (как её считает Telegram для лимита caption 1024)."""
    without_tags = re.sub(r"<[^>]+>", "", text or "")
    return len(html.unescape(without_tags))


def _clean_offer_html(raw_html: str) -> str:
    """Сохраняет Telegram-форматирование (жирный, курсив, ссылки, цитаты), убирая случайную обёртку <pre>/<code>."""
    if not raw_html:
        return ""
    text = raw_html.strip()
    for _ in range(3):
        if text.startswith("<pre>") and text.endswith("</pre>"):
            text = text[5:-6].strip()
        elif text.startswith("<code>") and text.endswith("</code>"):
            text = text[6:-7].strip()
        else:
            break
    return text


def _safe_offer_desc_html(desc: Optional[str]) -> str:
    """Безопасно готовит HTML описания для Telegram (поддерживает и форматированные описания, и старый plain text)."""
    if not desc:
        return ""
    parts = []
    pos = 0
    for m in _ALLOWED_TG_TAG_RE.finditer(desc):
        chunk = desc[pos:m.start()]
        chunk = _BARE_AMP_RE.sub("&amp;", chunk).replace("<", "&lt;").replace(">", "&gt;")
        parts.append(chunk)
        parts.append(m.group(0))
        pos = m.end()
    tail = desc[pos:]
    tail = _BARE_AMP_RE.sub("&amp;", tail).replace("<", "&lt;").replace(">", "&gt;")
    parts.append(tail)
    return "".join(parts)


def _format_budget_label(price) -> str:
    val = Decimal(str(price or 0))
    if val <= 0:
        return "по договорённости"
    return f"{format_amount(val)} {CURRENCY_SYMBOL}"


def _format_offer_quantity_part(quantity: int, initial_quantity: Optional[int] = None) -> str:
    qty = max(0, int(quantity or 0))
    init_qty = int(initial_quantity) if initial_quantity is not None else qty
    if init_qty < qty:
        init_qty = qty
    if init_qty <= 1:
        return ""
    if qty < init_qty:
        return f"<b>Количество:</b> осталось {qty} из {init_qty} шт.\n"
    return f"<b>Количество:</b> {qty} шт.\n"


def _build_offer_card_text(
    *,
    offer_type: str,
    title: str,
    description: Optional[str],
    price,
    seller_username: str,
    quantity: int,
    expires_str: str,
    initial_quantity: Optional[int] = None,
) -> str:
    escaped_title = escape(title or "")
    escaped_desc = _safe_offer_desc_html(description) if description else ""
    desc_part = f"<b>Описание:</b> {escaped_desc}\n" if description else ""
    quantity_part = _format_offer_quantity_part(quantity, initial_quantity)
    expiry_part = f"<b>Срок действия:</b> до {expires_str}\n"
    if offer_type == "request":
        return LEXICON_RU["msg_request_card"].format(
            title=escaped_title,
            desc_part=desc_part,
            budget_label=_format_budget_label(price),
            seller_username=escape(seller_username),
            quantity_part=quantity_part,
            expiry_part=expiry_part,
        )
    return LEXICON_RU["msg_offer_card"].format(
        title=escaped_title,
        desc_part=desc_part,
        price=format_amount(Decimal(str(price or 0))),
        currency_symbol=CURRENCY_SYMBOL,
        seller_username=escape(seller_username),
        quantity_part=quantity_part,
        expiry_part=expiry_part,
    )


async def save_message_ids(state: FSMContext, *msg_ids: int):
    data = await state.get_data()
    capped = add_message_ids_to_state(data, *msg_ids)
    await state.update_data(message_ids=capped)

async def cleanup_offer_dialog(state: FSMContext, bot: Bot, chat_id: int):
    """Удаляет все сообщения, отправленные в ходе диалога создания объявления."""
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    if message_ids:
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=message_ids)
        except Exception as e:
            logger.warning(f"Could not delete messages in offer dialog cleanup: {e}")
    await state.clear()

async def cancel_offer_creation(event: Message | CallbackQuery, state: FSMContext, bot: Bot):
    """Общая функция отмены создания объявления."""
    chat_id = event.chat.id if isinstance(event, Message) else event.message.chat.id
    await cleanup_offer_dialog(state, bot, chat_id)
    from app.handlers.user_commands import show_main_menu
    await show_main_menu(event)

# --- Перехват отмены /cancel или слова cancel в состояниях OfferCreationStates ---
@router.message(Command("cancel"), StateFilter(OfferCreationStates))
@router.message(F.text.lower() == "cancel", StateFilter(OfferCreationStates))
async def cmd_cancel_offer_creation(message: Message, state: FSMContext, bot: Bot):
    await cancel_offer_creation(message, state, bot)

# --- Начало создания объявления (команда /offer и инлайн-кнопка) ---
@router.message(Command("offer", "create_offer", ignore_case=True), F.chat.type == "private")
async def cmd_offer_creation(message: Message, state: FSMContext):
    user_id = message.from_user.id
    user = await db.get_user(telegram_id=user_id)
    if not user:
        await message.reply("❌ Сначала запустите бота командой /start!")
        return

    await state.clear()
    prompt = await message.answer(
        LEXICON_RU["msg_offer_choose_type"],
        parse_mode="HTML",
        reply_markup=get_offer_type_keyboard()
    )
    await state.update_data(message_ids=[message.message_id, prompt.message_id])
    await state.set_state(OfferCreationStates.waiting_for_offer_type)


@router.callback_query(GeneralAction.filter(F.action == "menu_create_offer"))
async def start_offer_creation(callback: CallbackQuery, state: FSMContext, bot: Bot):
    user_id = callback.from_user.id
    user = await db.get_user(telegram_id=user_id)
    if not user:
        await callback.answer("❌ Сначала запустите бота в ЛС!", show_alert=True)
        return

    await state.clear()
    prompt = await callback.message.answer(
        LEXICON_RU["msg_offer_choose_type"],
        parse_mode="HTML",
        reply_markup=get_offer_type_keyboard()
    )
    message_ids = [callback.message.message_id, prompt.message_id]
    await state.update_data(message_ids=message_ids)
    await state.set_state(OfferCreationStates.waiting_for_offer_type)
    await callback.answer()


@router.callback_query(F.data.in_({"offer_type:offer", "offer_type:request"}), OfferCreationStates.waiting_for_offer_type)
async def process_offer_type_selection(callback: CallbackQuery, state: FSMContext):
    offer_type = callback.data.split(":", 1)[1]
    await state.update_data(offer_type=offer_type)
    title_prompt_key = "msg_request_prompt_title" if offer_type == "request" else "msg_offer_prompt_title"
    prompt = await callback.message.answer(
        LEXICON_RU[title_prompt_key],
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
        ]])
    )
    await save_message_ids(state, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_title)
    await callback.answer()

# --- Ввод названия ---
@router.message(OfferCreationStates.waiting_for_title)
async def process_offer_title(message: Message, state: FSMContext, bot: Bot):
    title = (message.text or "").strip()
    if not title:
        return # Игнорируем пустые сообщения/медиа
    if title.lower() == "cancel" or title.startswith("/"):
        await cancel_offer_creation(message, state, bot)
        return
        
    if len(title) > 120:
        title = title[:117] + "..."
        
    await state.update_data(title=title)
    
    # Запрашиваем описание
    cur_data = await state.get_data()
    desc_prompt_key = "msg_request_prompt_desc" if cur_data.get("offer_type") == "request" else "msg_offer_prompt_desc"
    prompt = await message.answer(
        LEXICON_RU[desc_prompt_key],
        parse_mode="HTML",
        reply_markup=get_offer_desc_skip_keyboard()
    )
    await save_message_ids(state, message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_description)

# --- Ввод описания (или пропуск) ---
@router.callback_query(GeneralAction.filter(F.action == "skip_desc"), OfferCreationStates.waiting_for_description)
async def process_offer_desc_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(description=None)
    cur_data = await state.get_data()
    is_request = cur_data.get("offer_type") == "request"
    price_text = LEXICON_RU["msg_request_prompt_price"] if is_request else LEXICON_RU["msg_offer_prompt_price"].format(currency_symbol=CURRENCY_SYMBOL)
    price_kb = get_request_budget_skip_keyboard() if is_request else InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    ]])
    prompt = await callback.message.answer(price_text, parse_mode="HTML", reply_markup=price_kb)
    await save_message_ids(state, callback.message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_price)
    await callback.answer()

@router.message(OfferCreationStates.waiting_for_description)
async def process_offer_desc(message: Message, state: FSMContext, bot: Bot):
    desc = (message.text or "").strip()
    if not desc:
        return
    if desc.lower() == "cancel" or desc.startswith("/"):
        await cancel_offer_creation(message, state, bot)
        return
    if len(desc) > 3400:
        prompt = await message.answer(
            "❌ Описание слишком длинное (максимум 3400 символов). Пожалуйста, сократите текст и отправьте снова.",
            reply_markup=get_offer_desc_skip_keyboard()
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        return

    formatted_desc = _clean_offer_html(message.html_text or escape(desc))
    await state.update_data(description=formatted_desc)
    
    # Запрашиваем цену / вознаграждение
    cur_data = await state.get_data()
    is_request = cur_data.get("offer_type") == "request"
    price_text = LEXICON_RU["msg_request_prompt_price"] if is_request else LEXICON_RU["msg_offer_prompt_price"].format(currency_symbol=CURRENCY_SYMBOL)
    price_kb = get_request_budget_skip_keyboard() if is_request else InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
    ]])
    prompt = await message.answer(price_text, parse_mode="HTML", reply_markup=price_kb)
    await save_message_ids(state, message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_price)

# --- Ввод цены / вознаграждения ---
@router.callback_query(F.data == "offer_req_budget_zero", OfferCreationStates.waiting_for_price)
async def process_request_budget_zero(callback: CallbackQuery, state: FSMContext):
    await state.update_data(price="0", quantity=1)
    prompt = await callback.message.answer(
        LEXICON_RU["msg_offer_prompt_duration"],
        parse_mode="HTML",
        reply_markup=get_offer_duration_skip_keyboard()
    )
    await save_message_ids(state, callback.message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_duration)
    await callback.answer()


@router.message(OfferCreationStates.waiting_for_price)
async def process_offer_price(message: Message, state: FSMContext, bot: Bot):
    from app.utils import validate_amount
    cur_data = await state.get_data()
    is_request = cur_data.get("offer_type") == "request"
    raw_txt = (message.text or "").strip()

    if is_request and raw_txt == "0":
        price = Decimal("0")
    else:
        try:
            price = validate_amount(raw_txt)
        except ValueError:
            err_kb = get_request_budget_skip_keyboard() if is_request else InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack())
            ]])
            prompt = await message.answer(
                LEXICON_RU["err_offer_price_invalid"],
                reply_markup=err_kb
            )
            await save_message_ids(state, message.message_id, prompt.message_id)
            return

    await state.update_data(price=str(price))

    if is_request:
        # Для запроса по умолчанию 1 исполнитель (при желании можно поменять через «✏️ Изменить» в предпросмотре)
        await state.update_data(quantity=1)
        prompt = await message.answer(
            LEXICON_RU["msg_offer_prompt_duration"],
            parse_mode="HTML",
            reply_markup=get_offer_duration_skip_keyboard()
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        await state.set_state(OfferCreationStates.waiting_for_duration)
        return

    # Запрашиваем количество (для Предложения)
    prompt = await message.answer(
        LEXICON_RU["msg_offer_prompt_quantity"],
        parse_mode="HTML",
        reply_markup=get_offer_quantity_skip_keyboard()
    )
    await save_message_ids(state, message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_quantity)


# --- Ввод количества (или пропуск) ---
@router.callback_query(GeneralAction.filter(F.action == "skip_quantity"), OfferCreationStates.waiting_for_quantity)
async def process_offer_quantity_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(quantity=1)
    
    # Запрашиваем срок действия
    prompt = await callback.message.answer(
        LEXICON_RU["msg_offer_prompt_duration"],
        parse_mode="HTML",
        reply_markup=get_offer_duration_skip_keyboard()
    )
    await save_message_ids(state, callback.message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_duration)
    await callback.answer()


@router.message(OfferCreationStates.waiting_for_quantity)
async def process_offer_quantity(message: Message, state: FSMContext, bot: Bot):
    qty_str = (message.text or "").strip()
    try:
        quantity = int(qty_str)
        if quantity <= 0:
            raise ValueError()
    except ValueError:
        # Ошибка ввода количества
        prompt = await message.answer(
            LEXICON_RU["err_offer_quantity_invalid"],
            reply_markup=get_offer_quantity_skip_keyboard()
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        return
        
    await state.update_data(quantity=quantity)
    
    # Запрашиваем срок действия
    prompt = await message.answer(
        LEXICON_RU["msg_offer_prompt_duration"],
        parse_mode="HTML",
        reply_markup=get_offer_duration_skip_keyboard()
    )
    await save_message_ids(state, message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_duration)


# --- Ввод срока действия (или пропуск) ---
async def _ask_offer_next_after_duration(target_msg: Message, state: FSMContext, *extra_msg_ids: int):
    """Для предложений спрашивает необязательную скрытую ссылку доступа; для запросов — сразу фото."""
    data = await state.get_data()
    if data.get("offer_type", "offer") == "request":
        await state.update_data(delivery_link=None)
        prompt = await target_msg.answer(
            LEXICON_RU["msg_offer_prompt_photo"],
            parse_mode="HTML",
            reply_markup=get_offer_photo_skip_keyboard()
        )
        await save_message_ids(state, *extra_msg_ids, prompt.message_id)
        await state.set_state(OfferCreationStates.waiting_for_photo)
        return
    prompt = await target_msg.answer(
        LEXICON_RU["msg_offer_prompt_delivery_link"],
        parse_mode="HTML",
        reply_markup=get_offer_delivery_link_skip_keyboard(),
        disable_web_page_preview=True,
    )
    await save_message_ids(state, *extra_msg_ids, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_delivery_link)


@router.callback_query(GeneralAction.filter(F.action == "skip_duration"), OfferCreationStates.waiting_for_duration)
async def process_offer_duration_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(duration_days=14)
    await _ask_offer_next_after_duration(callback.message, state, callback.message.message_id)
    await callback.answer()


@router.message(OfferCreationStates.waiting_for_duration)
async def process_offer_duration(message: Message, state: FSMContext, bot: Bot):
    dur_str = (message.text or "").strip()
    try:
        duration_days = int(dur_str)
        if duration_days <= 0:
            raise ValueError()
    except ValueError:
        # Ошибка ввода срока действия
        prompt = await message.answer(
            LEXICON_RU["err_offer_duration_invalid"],
            reply_markup=get_offer_duration_skip_keyboard()
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        return

    await state.update_data(duration_days=duration_days)
    await _ask_offer_next_after_duration(message, state, message.message_id)


# --- Ввод скрытой ссылки / доступа (или пропуск) ---
@router.callback_query(GeneralAction.filter(F.action == "skip_delivery_link"), OfferCreationStates.waiting_for_delivery_link)
async def process_offer_delivery_link_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(delivery_link=None)
    prompt = await callback.message.answer(
        LEXICON_RU["msg_offer_prompt_photo"],
        parse_mode="HTML",
        reply_markup=get_offer_photo_skip_keyboard()
    )
    await save_message_ids(state, callback.message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_photo)
    await callback.answer()


@router.message(OfferCreationStates.waiting_for_delivery_link)
async def process_offer_delivery_link(message: Message, state: FSMContext, bot: Bot):
    try:
        delivery_link = normalize_delivery_link(message.text)
    except ValueError as e:
        err_key = (
            "err_offer_delivery_link_too_long"
            if str(e) == "delivery_link_too_long"
            else "msg_offer_prompt_delivery_link"
        )
        prompt = await message.answer(
            LEXICON_RU[err_key],
            parse_mode="HTML",
            reply_markup=get_offer_delivery_link_skip_keyboard(),
            disable_web_page_preview=True,
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        return

    await state.update_data(delivery_link=delivery_link)
    prompt = await message.answer(
        LEXICON_RU["msg_offer_prompt_photo"],
        parse_mode="HTML",
        reply_markup=get_offer_photo_skip_keyboard()
    )
    await save_message_ids(state, message.message_id, prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_photo)


# --- Ввод фото (или пропуск) ---
async def show_offer_preview(chat_id: int, state: FSMContext, bot: Bot):
    """Показывает предпросмотр объявления перед подтверждением публикации."""
    data = await state.get_data()
    title = data['title']
    description = data.get('description')
    price = data['price']
    quantity = data.get('quantity', 1)
    duration_days = data.get('duration_days', 14)
    photo_id = data.get('photo_id')
    message_ids = data.get('message_ids', [])
    
    offer_type = data.get('offer_type', 'offer')
    user = await db.get_user(telegram_id=chat_id)
    raw_seller_username = user['username'] if user and user['username'] else f"id{chat_id}"

    from datetime import datetime, timedelta
    expires_dt = datetime.now() + timedelta(days=duration_days)
    expires_str = expires_dt.strftime("%d.%m.%Y")

    card_text = _build_offer_card_text(
        offer_type=offer_type,
        title=title,
        description=description,
        price=price,
        seller_username=raw_seller_username,
        quantity=quantity,
        expires_str=expires_str,
    )
    
    private_delivery_note = (
        format_preview_delivery_note(data.get("delivery_link"))
        if offer_type != "request"
        else ""
    )
    preview_text = LEXICON_RU["msg_offer_preview_header"] + card_text + private_delivery_note + LEXICON_RU["msg_offer_preview_confirm"]
    
    keyboard = get_offer_confirm_keyboard(offer_id=0) # 0 означает, что объявление еще не создано в БД
    
    sent_ids = []
    if photo_id:
        if _plain_html_len(preview_text) <= TELEGRAM_CAPTION_LIMIT:
            try:
                prompt = await bot.send_photo(
                    chat_id=chat_id,
                    photo=photo_id,
                    caption=preview_text,
                    parse_mode="HTML",
                    reply_markup=keyboard
                )
                sent_ids.append(prompt.message_id)
            except TelegramBadRequest as e:
                if "caption is too long" not in str(e).lower():
                    raise
                photo_msg = await bot.send_photo(chat_id=chat_id, photo=photo_id)
                prompt = await bot.send_message(
                    chat_id=chat_id,
                    text=preview_text,
                    parse_mode="HTML",
                    reply_markup=keyboard
                )
                sent_ids.extend([photo_msg.message_id, prompt.message_id])
        else:
            photo_msg = await bot.send_photo(chat_id=chat_id, photo=photo_id)
            prompt = await bot.send_message(
                chat_id=chat_id,
                text=preview_text,
                parse_mode="HTML",
                reply_markup=keyboard
            )
            sent_ids.extend([photo_msg.message_id, prompt.message_id])
    else:
        prompt = await bot.send_message(
            chat_id=chat_id,
            text=preview_text,
            parse_mode="HTML",
            reply_markup=keyboard
        )
        sent_ids.append(prompt.message_id)

    capped = add_message_ids_to_state({'message_ids': message_ids}, *sent_ids)
    await state.update_data(message_ids=capped, confirm_msg_id=prompt.message_id)
    await state.set_state(OfferCreationStates.waiting_for_confirmation)


@router.callback_query(GeneralAction.filter(F.action == "skip_photo"), OfferCreationStates.waiting_for_photo)
async def process_offer_photo_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(photo_id=None)
    await save_message_ids(state, callback.message.message_id)
    await show_offer_preview(callback.message.chat.id, state, bot)
    await callback.answer()


@router.message(OfferCreationStates.waiting_for_photo)
async def process_offer_photo(message: Message, state: FSMContext, bot: Bot):
    if not message.photo:
        # Требуем именно фото
        prompt = await message.answer(
            LEXICON_RU["err_offer_photo_invalid"],
            reply_markup=get_offer_photo_skip_keyboard()
        )
        await save_message_ids(state, message.message_id, prompt.message_id)
        return
        
    # Берем фото наибольшего разрешения (последнее в списке)
    photo_id = message.photo[-1].file_id
    await state.update_data(photo_id=photo_id)
    await save_message_ids(state, message.message_id)
    await show_offer_preview(message.chat.id, state, bot)


# --- Подтверждение публикации (кнопка Опубликовать) ---
@router.callback_query(OfferAction.filter(F.action == "publish"), OfferCreationStates.waiting_for_confirmation)
async def process_offer_publish(callback: CallbackQuery, callback_data: OfferAction, state: FSMContext, bot: Bot):
    data = await state.get_data()
    title = data['title']
    description = data.get('description')
    price = data['price']
    photo_id = data.get('photo_id')
    quantity = data.get('quantity', 1)
    duration_days = data.get('duration_days', 14)
    offer_type = data.get('offer_type', 'offer')
    delivery_link = data.get('delivery_link') if offer_type != 'request' else None

    user_id = callback.from_user.id
    user = await db.get_user(telegram_id=user_id)
    if not user:
        await callback.answer("Ошибка пользователя.")
        return

    # 1. Создаем предложение или запрос в базе данных
    try:
        offer_id = await db.create_offer(
            seller_telegram_id=user_id,
            title=title,
            description=description,
            price=price,
            photo_id=photo_id,
            quantity=quantity,
            duration_days=duration_days,
            offer_type=offer_type,
            delivery_link=delivery_link
        )
    except Exception as e:
        logger.error(f"Error creating offer: {e}")
        await callback.answer("❌ Произошла ошибка при сохранении объявления.")
        return
        
    # 2. Очищаем диалог создания в ЛС
    await cleanup_offer_dialog(state, bot, callback.message.chat.id)
    
    # 3. Форматируем карточку для группы
    offer = await db.get_offer(offer_id)
    expires_str = offer['expires_at'].strftime("%d.%m.%Y")
    
    escaped_title = escape(title)
    raw_seller_username = user['username'] if user['username'] else f"id{user_id}"
    card_text = _build_offer_card_text(
        offer_type=offer_type,
        title=title,
        description=description,
        price=price,
        seller_username=raw_seller_username,
        quantity=quantity,
        expires_str=expires_str,
    )

    keyboard = await _get_offer_group_kb_with_rep(bot, offer_id, price, offer_type=offer_type, seller_id=user.get('id'))
    
    # Получаем ID топика для биржи обмена
    market_thread_str = await db.get_setting("market_thread_id")
    message_thread_id = None
    if market_thread_str and market_thread_str.isdigit():
        thread_val = int(market_thread_str)
        if thread_val > 0:
            message_thread_id = thread_val
            
    # 4. Отправляем в группу
    try:
        if photo_id:
            if _plain_html_len(card_text) <= TELEGRAM_CAPTION_LIMIT:
                try:
                    msg = await bot.send_photo(
                        chat_id=MAIN_GROUP_ID,
                        photo=photo_id,
                        caption=card_text,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                        message_thread_id=message_thread_id
                    )
                except TelegramBadRequest as e:
                    if "caption is too long" not in str(e).lower():
                        raise
                    await bot.send_photo(
                        chat_id=MAIN_GROUP_ID,
                        photo=photo_id,
                        caption=f"📦 <b>{escaped_title}</b>",
                        parse_mode="HTML",
                        message_thread_id=message_thread_id
                    )
                    msg = await bot.send_message(
                        chat_id=MAIN_GROUP_ID,
                        text=card_text,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                        message_thread_id=message_thread_id
                    )
            else:
                await bot.send_photo(
                    chat_id=MAIN_GROUP_ID,
                    photo=photo_id,
                    caption=f"📦 <b>{escaped_title}</b>",
                    parse_mode="HTML",
                    message_thread_id=message_thread_id
                )
                msg = await bot.send_message(
                    chat_id=MAIN_GROUP_ID,
                    text=card_text,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                    message_thread_id=message_thread_id
                )
        else:
            msg = await bot.send_message(
                chat_id=MAIN_GROUP_ID,
                text=card_text,
                parse_mode="HTML",
                reply_markup=keyboard,
                message_thread_id=message_thread_id
            )
            
        # Записываем ID сообщения в БД
        await db.update_offer_message(offer_id, int(MAIN_GROUP_ID), msg.message_id)
    except Exception as e:
        logger.error(f"Error publishing offer to group: {e}")
        await callback.message.answer("⚠️ Объявление сохранено, но не удалось опубликовать его в группе. Обратитесь к администратору.")
        return
        
    # 5. Сообщаем об успехе
    from app.keyboards import get_back_to_menu_keyboard
    await callback.message.answer(LEXICON_RU["msg_offer_created_success"], reply_markup=get_back_to_menu_keyboard(), parse_mode="HTML")
    await callback.answer()


# --- Отмена диалога создания (по кнопке Отмена) ---
@router.callback_query(GeneralAction.filter(F.action == "cancel_dialog"), OfferCreationStates)
async def process_offer_cancel_btn(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await cancel_offer_creation(callback, state, bot)


# --- Покупка предложения (Callback в группе) ---
@router.callback_query(OfferAction.filter(F.action == "buy"))
async def process_offer_buy(callback: CallbackQuery, callback_data: OfferAction, bot: Bot):
    buyer_telegram_id = callback.from_user.id
    offer_id = callback_data.offer_id
    
    # Сначала проверяем, зарегистрирован ли покупатель
    buyer = await db.get_user(telegram_id=buyer_telegram_id)
    if not buyer:
        await callback.answer("❌ Сначала запустите бота в личных сообщениях!", show_alert=True)
        return
        
    try:
        # Выполняем покупку в атомарной транзакции
        res = await db.execute_offer_purchase(offer_id, buyer_telegram_id)
        
        offer = res['offer']
        seller = res['seller']
        buyer = res['buyer']
        price = res['price']
        price_str = format_amount(Decimal(str(price)))
        remaining_quantity = res['remaining_quantity']
        
        # Сделка успешна!
        # 1. Отвечаем во всплывающем окне
        init_qty = int(offer.get('initial_quantity') or remaining_quantity or 1)
        if remaining_quantity > 0 and init_qty > 1:
            await callback.answer(
                f"✅ Покупка успешно совершена! Осталось: {remaining_quantity} из {init_qty} шт.",
                show_alert=True,
            )
        else:
            await callback.answer("✅ Покупка успешно совершена!", show_alert=True)
        
        # 2. Обновляем сообщение в группе
        raw_seller_username = seller['username'] if seller['username'] else f"id{seller['telegram_id']}"
        raw_buyer_username = buyer['username'] if buyer['username'] else f"id{buyer['telegram_id']}"
        seller_username = escape(raw_seller_username)
        buyer_username = escape(raw_buyer_username)
        
        escaped_title = escape(offer['title'])
        
        if remaining_quantity > 0:
            # Сделка совершена, но товар еще остался — обновляем счётчик «осталось X из Y шт.»
            expires_str = offer['expires_at'].strftime("%d.%m.%Y")
            updated_card_text = _build_offer_card_text(
                offer_type=offer.get('offer_type') or 'offer',
                title=offer['title'],
                description=offer.get('description'),
                price=price,
                seller_username=raw_seller_username,
                quantity=remaining_quantity,
                expires_str=expires_str,
                initial_quantity=init_qty,
            )
            keyboard = await _get_offer_group_kb_with_rep(bot, offer_id, price, offer_type=offer.get('offer_type') or 'offer', seller_id=seller.get('id'))
            
            try:
                if callback.message.photo:
                    await bot.edit_message_caption(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        caption=updated_card_text,
                        parse_mode="HTML",
                        reply_markup=keyboard
                    )
                else:
                    await bot.edit_message_text(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        text=updated_card_text,
                        parse_mode="HTML",
                        reply_markup=keyboard
                    )
            except Exception as e:
                logger.error(f"Error editing message caption on decrement: {e}")
        else:
            # Товара больше нет — сделка полностью завершена
            sold_text = LEXICON_RU["msg_offer_card_sold"].format(
                title=escaped_title,
                seller_username=seller_username,
                buyer_username=buyer_username,
                price=price_str,
                currency_symbol=CURRENCY_SYMBOL
            )
            
            sold_kb = await _get_sold_group_kb_with_rep(bot, seller.get('id'), offer_id=offer.get('id'))
            try:
                if callback.message.photo:
                    await bot.edit_message_caption(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        caption=sold_text,
                        parse_mode="HTML",
                        reply_markup=sold_kb
                    )
                else:
                    await bot.edit_message_text(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        text=sold_text,
                        parse_mode="HTML",
                        reply_markup=sold_kb
                    )
            except Exception as e:
                logger.error(f"Error editing message to sold: {e}")
            
        # 3. Отправляем уведомления покупателю (с авто-ссылкой, если есть) и продавцу
        raw_delivery_link = (offer.get('delivery_link') or '').strip()
        delivery_url = build_delivery_button_url(raw_delivery_link)

        # Сначала отправляем покупателю, чтобы предупредить продавца, если бот заблокирован
        buyer_notified = True
        try:
            if raw_delivery_link:
                buyer_msg = (
                    f"✅ Вы успешно приобрели <b>«{html.escape(offer['title'])}»</b> за <b>{price_str} {CURRENCY_SYMBOL}</b>!\n"
                    f"👤 Продавец: @{seller_username}\n\n"
                    f"🔗 <b>Ваш доступ / ссылка:</b>\n"
                    f"{format_delivery_block_html(raw_delivery_link)}\n\n"
                    f"<i>Ссылка также сохранена в разделе «Мои покупки» (/menu), чтобы не потерялась.</i>"
                )
            else:
                buyer_msg = LEXICON_RU["msg_offer_purchase_success_buyer"].format(
                    title=html.escape(offer['title']),
                    seller_username=seller_username,
                    price=price_str,
                    currency_symbol=CURRENCY_SYMBOL
                )

            buyer_kb = (
                get_deal_confirm_button_keyboard(res['transaction_id'], delivery_url=delivery_url)
                if (res.get('transaction_id') or delivery_url)
                else None
            )
            await bot.send_message(
                chat_id=buyer['telegram_id'],
                text=buyer_msg,
                reply_markup=buyer_kb,
                parse_mode="HTML",
                disable_web_page_preview=bool(raw_delivery_link),
            )
        except Exception as e:
            logger.warning(f"Could not notify buyer {buyer['telegram_id']}: {e}")
            buyer_notified = False

        # Продавцу
        seller_notified = True
        try:
            seller_msg = LEXICON_RU["msg_offer_purchase_success_seller"].format(
                title=html.escape(offer['title']),
                buyer_username=buyer_username,
                price=price_str,
                currency_symbol=CURRENCY_SYMBOL
            )
            if raw_delivery_link:
                if buyer_notified:
                    seller_msg += "\n\n🔗 <i>Скрытая ссылка автоматически отправлена покупателю в ЛС.</i>"
                else:
                    seller_msg += (
                        "\n\n⚠️ <b>Не удалось автоматически отправить ссылку покупателю в ЛС</b> "
                        "(возможно, он заблокировал бота). Передайте доступ вручную."
                    )
            await bot.send_message(
                chat_id=seller['telegram_id'],
                text=seller_msg,
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not notify seller {seller['telegram_id']}: {e}")
            seller_notified = False

        if not seller_notified and buyer_notified:
            try:
                await bot.send_message(
                    chat_id=buyer['telegram_id'],
                    text=LEXICON_RU["warning_seller_not_notified"].format(seller_username=seller_username).strip(),
                    parse_mode="HTML",
                )
            except Exception:
                pass

    except ValueError as e:
        err_msg = str(e)
        if err_msg == "cannot_buy_own_offer":
            await callback.answer(LEXICON_RU["err_offer_own_purchase"], show_alert=True)
        elif err_msg == "insufficient_funds":
            await callback.answer(LEXICON_RU["err_offer_insufficient_funds"], show_alert=True)
        elif err_msg == "already_purchased_offer":
            existing_offer = await db.get_offer(offer_id)
            raw_link = (existing_offer.get("delivery_link") or "").strip() if existing_offer else ""
            if raw_link:
                existing_tx_id = await db.get_buyer_offer_purchase_tx_id(offer_id, buyer_telegram_id)
                url = build_delivery_button_url(raw_link)
                try:
                    await bot.send_message(
                        chat_id=buyer_telegram_id,
                        text=(
                            f"ℹ️ Вы уже оплатили <b>«{html.escape(existing_offer['title'])}»</b> — повторно отправляем ваш доступ:\n\n"
                            f"🔗 {format_delivery_block_html(raw_link)}"
                        ),
                        reply_markup=get_deal_confirm_button_keyboard(existing_tx_id, delivery_url=url),
                        parse_mode="HTML",
                        disable_web_page_preview=True,
                    )
                    await callback.answer(
                        "ℹ️ Вы уже купили это объявление — ссылку повторно отправили вам в личку!",
                        show_alert=True,
                    )
                except Exception:
                    await callback.answer(
                        "ℹ️ Вы уже купили это объявление. Откройте /menu → «Мои покупки», чтобы забрать ссылку.",
                        show_alert=True,
                    )
            else:
                await callback.answer("ℹ️ Вы уже купили это объявление.", show_alert=True)
        elif err_msg == "offer_already_sold":
            await callback.answer(LEXICON_RU["err_offer_already_sold"], show_alert=True)
        elif err_msg == "offer_already_cancelled":
            await callback.answer(LEXICON_RU["err_offer_already_cancelled"], show_alert=True)
        elif err_msg == "offer_not_found":
            await callback.answer(LEXICON_RU["err_offer_not_found"], show_alert=True)
        elif err_msg == "offer_expired":
            await callback.answer(LEXICON_RU["err_offer_expired"], show_alert=True)
        else:
            logger.error(f"Purchase error: {err_msg}")
            await callback.answer("❌ Ошибка при проведении сделки.", show_alert=True)
    except Exception as e:
        logger.error(f"Unexpected purchase error: {e}")
        await callback.answer("❌ Произошла непредвиденная ошибка.", show_alert=True)


# --- Отмена объявления в группе продавцом или администратором ---
@router.callback_query(OfferAction.filter(F.action == "cancel"))
async def process_offer_cancel_in_group(callback: CallbackQuery, callback_data: OfferAction, bot: Bot):
    offer_id = callback_data.offer_id
    user_telegram_id = callback.from_user.id

    offer = await db.get_offer(offer_id)
    if not offer:
        await callback.answer(LEXICON_RU["err_offer_not_found"], show_alert=True)
        return
    if offer['status'] == 'sold':
        await callback.answer(LEXICON_RU["err_offer_already_sold"], show_alert=True)
        return
    if offer['status'] == 'cancelled':
        await callback.answer(LEXICON_RU["err_offer_already_cancelled"], show_alert=True)
        return

    cancelled = await db.cancel_offer(offer_id, user_telegram_id)
    if not cancelled:
        await callback.answer("❌ Снять объявление может только автор или администратор.", show_alert=True)
        return

    raw_seller_username = offer.get('seller_username') or f"id{offer.get('seller_telegram_id') or offer['seller_id']}"
    if offer.get('offer_type') == 'request':
        cancelled_text = LEXICON_RU["msg_request_card_cancelled"].format(
            title=escape(offer['title']),
            seller_username=escape(raw_seller_username),
            budget_label=_format_budget_label(offer['price']),
        )
    else:
        cancelled_text = LEXICON_RU["msg_offer_card_cancelled"].format(
            title=escape(offer['title']),
            seller_username=escape(raw_seller_username),
            price=format_amount(Decimal(str(offer['price'] or 0))),
            currency_symbol=CURRENCY_SYMBOL
        )
    try:
        if callback.message.photo:
            await bot.edit_message_caption(
                chat_id=callback.message.chat.id,
                message_id=callback.message.message_id,
                caption=cancelled_text,
                parse_mode="HTML",
                reply_markup=None
            )
        else:
            await bot.edit_message_text(
                chat_id=callback.message.chat.id,
                message_id=callback.message.message_id,
                text=cancelled_text,
                parse_mode="HTML",
                reply_markup=None
            )
    except Exception as e:
        logger.error(f"Error updating cancelled offer message: {e}")

    await callback.answer(LEXICON_RU["msg_offer_cancelled_success"], show_alert=True)


# =============================================================================
# РЕДАКТИРОВАНИЕ ЧЕРНОВИКА ОБЪЯВЛЕНИЯ ПЕРЕД ПУБЛИКАЦИЕЙ
# =============================================================================

_OFFER_FIELD_LABELS = {
    "title": "📝 Название",
    "description": "📄 Описание",
    "price": "💰 Цена (в орфах)",
    "quantity": "📦 Количество",
    "duration_days": "⏳ Срок актуальности (дней)",
    "delivery_link": "🔗 Скрытая ссылка после покупки",
    "photo": "📷 Фото",
}


@router.callback_query(OfferAction.filter(F.action == "edit_draft"), OfferCreationStates.waiting_for_confirmation)
async def process_offer_edit_draft_menu(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    try:
        await callback.message.edit_reply_markup(
            reply_markup=get_offer_draft_edit_keyboard(data.get("offer_type", "offer"))
        )
    except TelegramBadRequest:
        pass
    await callback.answer("Выберите, какое поле поправить")


@router.callback_query(F.data.startswith("offer_draft_edit:"), OfferCreationStates.waiting_for_confirmation)
async def process_offer_draft_edit_field(callback: CallbackQuery, state: FSMContext, bot: Bot):
    field = callback.data.split(":", 1)[1]
    if field == "back":
        try:
            await callback.message.edit_reply_markup(reply_markup=get_offer_confirm_keyboard(offer_id=0))
        except TelegramBadRequest:
            pass
        await callback.answer()
        return

    if field not in _OFFER_FIELD_LABELS:
        await callback.answer("Неизвестное поле.")
        return

    data = await state.get_data()
    await state.update_data(edit_field=field)
    await state.set_state(OfferCreationStates.waiting_for_edit_field_value)

    rows = []
    extra_sent_ids = []
    if field == "title":
        cur_title = str(data.get("title") or "").strip()
        if cur_title:
            copy_msg = await callback.message.answer(escape(cur_title), parse_mode="HTML")
            extra_sent_ids.append(copy_msg.message_id)
            prompt_text = (
                "✏️ <b>Изменение названия</b>\n\n"
                "Скопируйте сообщение выше (нажатие / правый клик → «Копировать»), "
                "отредактируйте и отправьте новое название:"
            )
        else:
            prompt_text = "✏️ <b>Изменение названия</b>\n\nОтправьте новое название:"
    elif field == "description":
        cur_desc = data.get("description")
        if cur_desc:
            copy_msg = await callback.message.answer(_safe_offer_desc_html(cur_desc), parse_mode="HTML")
            extra_sent_ids.append(copy_msg.message_id)
            prompt_text = (
                "✏️ <b>Изменение описания</b>\n\n"
                "Скопируйте сообщение выше (нажатие / правый клик → «Копировать»), "
                "внесите правки и отправьте обновлённый текст.\n"
                "<i>Форматирование Telegram (жирный, курсив, ссылки) сохраняется.</i>"
            )
            rows.append([InlineKeyboardButton(text="🗑 Убрать описание", callback_data="offer_draft_clear:description")])
        else:
            prompt_text = (
                "✏️ <b>Добавление описания</b>\n\n"
                "Отправьте текст описания (форматирование Telegram сохраняется):"
            )
    elif field == "price":
        cur_val = escape(str(data.get("price") or ""))
        prompt_text = f"✏️ <b>Изменение цены</b>\n\nТекущая цена: <code>{cur_val}</code> {CURRENCY_SYMBOL}\nОтправьте новую цену в орфах:"
    elif field == "quantity":
        cur_val = data.get("quantity", 1)
        prompt_text = f"✏️ <b>Изменение количества</b>\n\nТекущее: <code>{cur_val}</code> шт.\nОтправьте новое количество:"
    elif field == "duration_days":
        cur_val = data.get("duration_days", 14)
        prompt_text = f"✏️ <b>Изменение срока актуальности</b>\n\nТекущий: <code>{cur_val}</code> дн.\nОтправьте новое число дней:"
    elif field == "delivery_link":
        cur_link = (data.get("delivery_link") or "").strip()
        if cur_link:
            prompt_text = (
                "🔗 <b>Изменение скрытой ссылки / доступа</b>\n\n"
                f"Текущее значение:\n{format_delivery_block_html(cur_link)}\n\n"
                "Отправьте новую ссылку/текст (в группе не появится):"
            )
            rows.append([InlineKeyboardButton(text="🗑 Убрать ссылку", callback_data="offer_draft_clear:delivery_link")])
        else:
            prompt_text = LEXICON_RU["msg_offer_prompt_delivery_link"]
    else:  # photo
        prompt_text = "📷 <b>Изменение фото</b>\n\nОтправьте новое фото товара или нажмите кнопку ниже, чтобы убрать картинку:"
        if data.get("photo_id"):
            rows.append([InlineKeyboardButton(text="🗑 Убрать фото", callback_data="offer_draft_clear:photo")])

    rows.append([InlineKeyboardButton(text="⬅️ Назад к предпросмотру", callback_data="offer_draft_back")])
    prompt = await callback.message.answer(
        prompt_text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
        disable_web_page_preview=(field == "delivery_link"),
    )
    await save_message_ids(state, *extra_sent_ids, prompt.message_id)
    await callback.answer()


@router.callback_query(F.data == "offer_draft_back", OfferCreationStates.waiting_for_edit_field_value)
async def process_offer_draft_edit_back(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(OfferCreationStates.waiting_for_confirmation)
    await show_offer_preview(callback.message.chat.id, state, bot)
    await callback.answer()


@router.callback_query(
    F.data.in_({"offer_draft_clear:description", "offer_draft_clear:photo", "offer_draft_clear:delivery_link"}),
    OfferCreationStates.waiting_for_edit_field_value,
)
async def process_offer_draft_clear_field(callback: CallbackQuery, state: FSMContext, bot: Bot):
    field = callback.data.split(":", 1)[1]
    if field == "description":
        await state.update_data(description=None)
    elif field == "photo":
        await state.update_data(photo_id=None)
    elif field == "delivery_link":
        await state.update_data(delivery_link=None)
    await show_offer_preview(callback.message.chat.id, state, bot)
    await callback.answer("✅ Обновлено")


@router.message(OfferCreationStates.waiting_for_edit_field_value)
async def process_offer_draft_edit_value(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    field = data.get("edit_field")
    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к предпросмотру", callback_data="offer_draft_back")]]
    )

    if field == "photo":
        if not message.photo:
            prompt = await message.answer(LEXICON_RU["err_offer_photo_invalid"], reply_markup=back_kb)
            await save_message_ids(state, message.message_id, prompt.message_id)
            return
        await state.update_data(photo_id=message.photo[-1].file_id)
        await save_message_ids(state, message.message_id)
        await show_offer_preview(message.chat.id, state, bot)
        return

    raw = (message.text or "").strip()
    if not raw:
        return
    if raw.lower() == "cancel" or raw.startswith("/"):
        await cancel_offer_creation(message, state, bot)
        return

    if field == "title":
        title = raw[:117] + "..." if len(raw) > 120 else raw
        await state.update_data(title=title)
    elif field == "description":
        if len(raw) > 3400:
            prompt = await message.answer(
                "❌ Описание слишком длинное (максимум 3400 символов). Пожалуйста, сократите текст.",
                reply_markup=back_kb,
            )
            await save_message_ids(state, message.message_id, prompt.message_id)
            return
        await state.update_data(description=_clean_offer_html(message.html_text or escape(raw)))
    elif field == "price":
        from app.utils import validate_amount
        if data.get("offer_type") == "request" and raw == "0":
            price = Decimal("0")
        else:
            try:
                price = validate_amount(raw)
            except ValueError:
                prompt = await message.answer(LEXICON_RU["err_offer_price_invalid"], reply_markup=back_kb)
                await save_message_ids(state, message.message_id, prompt.message_id)
                return
        await state.update_data(price=str(price))
    elif field == "quantity":
        try:
            quantity = int(raw)
            if quantity <= 0:
                raise ValueError()
        except ValueError:
            prompt = await message.answer(LEXICON_RU["err_offer_quantity_invalid"], reply_markup=back_kb)
            await save_message_ids(state, message.message_id, prompt.message_id)
            return
        await state.update_data(quantity=quantity)
    elif field == "duration_days":
        try:
            duration_days = int(raw)
            if duration_days <= 0:
                raise ValueError()
        except ValueError:
            prompt = await message.answer(LEXICON_RU["err_offer_duration_invalid"], reply_markup=back_kb)
            await save_message_ids(state, message.message_id, prompt.message_id)
            return
        await state.update_data(duration_days=duration_days)
    elif field == "delivery_link":
        try:
            delivery_link = normalize_delivery_link(raw)
        except ValueError:
            prompt = await message.answer(LEXICON_RU["err_offer_delivery_link_too_long"], reply_markup=back_kb)
            await save_message_ids(state, message.message_id, prompt.message_id)
            return
        await state.update_data(delivery_link=delivery_link)

    await save_message_ids(state, message.message_id)
    await show_offer_preview(message.chat.id, state, bot)


# =============================================================================
# РЕДАКТИРОВАНИЕ УЖЕ ОПУБЛИКОВАННОГО ОБЪЯВЛЕНИЯ (КНОПКА «✏️ Изменить» В ГРУППЕ)
# =============================================================================

def _format_live_offer_card(offer: dict) -> str:
    expires_at = offer.get("expires_at")
    expires_str = expires_at.strftime("%d.%m.%Y") if expires_at else "—"
    raw_seller = offer.get("seller_username") or f"id{offer.get('seller_telegram_id') or offer.get('seller_id')}"
    return _build_offer_card_text(
        offer_type=offer.get("offer_type") or "offer",
        title=offer.get("title") or "",
        description=offer.get("description"),
        price=offer.get("price"),
        seller_username=raw_seller,
        quantity=int(offer.get("quantity") or 1),
        expires_str=expires_str,
        initial_quantity=offer.get("initial_quantity"),
    )


def _format_live_offer_edit_summary(offer: dict) -> str:
    card = _format_live_offer_card(offer)
    offer_type = offer.get("offer_type") or "offer"
    private_note = format_preview_delivery_note(offer.get("delivery_link")) if offer_type != "request" else ""
    hint = (
        "<i>Выберите параметр ниже — изменения сразу обновятся в посте в группе (скрытая ссылка видна только вам и покупателям):</i>"
        if offer_type != "request"
        else "<i>Выберите параметр ниже — изменения сразу обновятся в опубликованном посте в группе:</i>"
    )
    return (
        f"✏️ <b>Редактирование объявления #{offer['id']}</b>\n\n"
        f"{card}{private_note}\n\n"
        f"{hint}"
    )


async def _can_edit_offer(offer: dict, user_telegram_id: int) -> bool:
    if offer.get("seller_telegram_id") == user_telegram_id:
        return True
    return await is_admin(user_telegram_id)


async def _sync_offer_group_message(bot: Bot, offer: dict) -> tuple[bool, Optional[str]]:
    """Обновляет опубликованный пост в группе после редактирования в ЛС."""
    chat_id = offer.get("chat_id")
    message_id = offer.get("message_id")
    if not chat_id or not message_id:
        return True, None

    card_text = _format_live_offer_card(offer)
    keyboard = await _get_offer_group_kb_with_rep(bot, offer["id"], offer["price"], offer_type=offer.get("offer_type") or "offer", seller_id=offer.get("seller_id"))

    if offer.get("photo_id"):
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=card_text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return True, None
        except TelegramBadRequest as e:
            err_l = str(e).lower()
            if "message is not modified" in err_l:
                return True, None
            if "there is no caption" in err_l or "message to edit not found" not in err_l and "caption is too long" not in err_l:
                try:
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=card_text,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                    return True, None
                except TelegramBadRequest as e2:
                    if "message is not modified" in str(e2).lower():
                        return True, None
                    return False, str(e2)
            if "caption is too long" in err_l:
                return False, "caption_too_long"
            return False, str(e)
    else:
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=card_text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return True, None
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                return True, None
            return False, str(e)


@router.callback_query(OfferAction.filter(F.action == "edit"))
async def process_offer_edit_in_group(callback: CallbackQuery, callback_data: OfferAction, bot: Bot):
    offer_id = callback_data.offer_id
    user_id = callback.from_user.id

    offer = await db.get_offer(offer_id)
    if not offer:
        await callback.answer(LEXICON_RU["err_offer_not_found"], show_alert=True)
        return
    if offer["status"] == "sold":
        await callback.answer(LEXICON_RU["err_offer_already_sold"], show_alert=True)
        return
    if offer["status"] == "cancelled":
        await callback.answer(LEXICON_RU["err_offer_already_cancelled"], show_alert=True)
        return
    if not await _can_edit_offer(offer, user_id):
        await callback.answer("❌ Редактировать объявление может только автор или администратор.", show_alert=True)
        return

    try:
        await bot.send_message(
            chat_id=user_id,
            text=_format_live_offer_edit_summary(offer),
            reply_markup=get_offer_live_edit_keyboard(offer_id, offer.get("offer_type") or "offer"),
            parse_mode="HTML",
        )
        await callback.answer("✏️ Меню редактирования отправлено вам в личные сообщения с ботом!", show_alert=True)
    except Exception:
        await callback.answer("❌ Не удалось написать в ЛС. Откройте чат с ботом и нажмите /start.", show_alert=True)


@router.message(Command("cancel"), StateFilter(OfferEditStates))
@router.message(F.text.lower() == "cancel", StateFilter(OfferEditStates))
async def cmd_cancel_offer_live_edit(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("✅ Редактирование объявления завершено.")


@router.callback_query(F.data.startswith("offer_live_edit:"))
async def process_offer_live_edit_action(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit():
        await callback.answer()
        return
    offer_id = int(parts[1])
    field = parts[2]
    user_id = callback.from_user.id

    if field == "done":
        await state.clear()
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.answer("✅ Редактирование завершено")
        return

    offer = await db.get_offer(offer_id)
    if not offer or offer["status"] != "active":
        await state.clear()
        await callback.answer("❌ Объявление уже не активно или удалено.", show_alert=True)
        return
    if not await _can_edit_offer(offer, user_id):
        await callback.answer("❌ Нет прав на редактирование.", show_alert=True)
        return

    if field == "back":
        await state.clear()
        await callback.message.edit_text(
            _format_live_offer_edit_summary(offer),
            reply_markup=get_offer_live_edit_keyboard(offer_id, offer.get("offer_type") or "offer"),
            parse_mode="HTML",
        )
        await callback.answer()
        return

    if field not in ("title", "description", "price", "quantity", "duration_days", "delivery_link"):
        await callback.answer("Неизвестное поле.")
        return

    await state.set_state(OfferEditStates.waiting_for_value)
    await state.update_data(live_offer_id=offer_id, live_edit_field=field)

    rows = []
    sent_copy_msg = False
    if field == "title":
        cur_title = str(offer.get("title") or "").strip()
        if cur_title:
            await callback.message.answer(escape(cur_title), parse_mode="HTML")
            sent_copy_msg = True
            prompt_text = (
                f"✏️ <b>Изменение названия</b> (объявление #{offer_id})\n\n"
                f"Скопируйте сообщение выше (нажатие / правый клик → «Копировать»), "
                f"отредактируйте и отправьте новое название:"
            )
        else:
            prompt_text = f"✏️ <b>Изменение названия</b> (объявление #{offer_id})\n\nОтправьте новое название:"
    elif field == "description":
        cur_desc = offer.get("description")
        if cur_desc:
            await callback.message.answer(_safe_offer_desc_html(cur_desc), parse_mode="HTML")
            sent_copy_msg = True
            prompt_text = (
                f"✏️ <b>Изменение описания</b> (объявление #{offer_id})\n\n"
                f"Скопируйте сообщение выше (нажатие / правый клик → «Копировать»), "
                f"внесите правки и отправьте обновлённый текст.\n"
                f"<i>Форматирование Telegram (жирный, курсив, ссылки) сохраняется.</i>"
            )
            rows.append([InlineKeyboardButton(text="🗑 Убрать описание", callback_data=f"offer_live_clear:{offer_id}:description")])
        else:
            prompt_text = (
                f"✏️ <b>Добавление описания</b> (объявление #{offer_id})\n\n"
                f"Отправьте текст описания (форматирование Telegram сохраняется):"
            )
    elif field == "price":
        cur_price_fmt = format_amount(Decimal(str(offer['price'] or 0)))
        prompt_text = f"✏️ <b>Изменение цены</b> (объявление #{offer_id})\n\nТекущая цена: <b>{cur_price_fmt}</b> {CURRENCY_SYMBOL}\nОтправьте новую цену в орфах:"
    elif field == "quantity":
        prompt_text = f"✏️ <b>Изменение количества</b> (объявление #{offer_id})\n\nТекущее: <b>{offer.get('quantity', 1)}</b> шт.\nОтправьте новое количество:"
    elif field == "delivery_link":
        cur_link = (offer.get("delivery_link") or "").strip()
        if cur_link:
            prompt_text = (
                f"🔗 <b>Скрытая ссылка / доступ</b> (объявление #{offer_id})\n\n"
                f"Текущее значение:\n{format_delivery_block_html(cur_link)}\n\n"
                "Отправьте новую ссылку или текст доступа (в группе она не появится):"
            )
            rows.append([InlineKeyboardButton(text="🗑 Убрать ссылку", callback_data=f"offer_live_clear:{offer_id}:delivery_link")])
        else:
            prompt_text = (
                f"🔗 <b>Добавление скрытой ссылки</b> (объявление #{offer_id})\n\n"
                "Отправьте ссылку на эфир, запись, гайд или чат (можно с кодом доступа). "
                "Бот автоматически пришлёт её новым покупателям сразу после оплаты:"
            )
    else:
        prompt_text = f"✏️ <b>Изменение срока актуальности</b> (объявление #{offer_id})\n\nОтправьте новое количество дней с сегодняшнего дня (например, 14):"

    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"offer_live_edit:{offer_id}:back")])
    if sent_copy_msg:
        await callback.message.answer(
            prompt_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            parse_mode="HTML",
            disable_web_page_preview=(field == "delivery_link"),
        )
    else:
        await callback.message.edit_text(
            prompt_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            parse_mode="HTML",
            disable_web_page_preview=(field == "delivery_link"),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("offer_live_clear:"))
async def process_offer_live_clear(callback: CallbackQuery, state: FSMContext, bot: Bot):
    parts = callback.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit():
        await callback.answer()
        return
    offer_id = int(parts[1])
    field = parts[2]
    offer = await db.get_offer(offer_id)
    if not offer or offer["status"] != "active" or not await _can_edit_offer(offer, callback.from_user.id):
        await callback.answer("❌ Нет доступа или объявление уже не активно.", show_alert=True)
        return

    if field == "description":
        updated = await db.update_offer_fields(offer_id, description=None)
        if updated:
            await _sync_offer_group_message(bot, updated)
            await state.clear()
            await callback.message.edit_text(
                _format_live_offer_edit_summary(updated),
                reply_markup=get_offer_live_edit_keyboard(offer_id, updated.get("offer_type") or "offer"),
                parse_mode="HTML",
            )
            await callback.answer("✅ Описание убрано и пост в группе обновлён!")
    elif field == "delivery_link":
        updated = await db.update_offer_fields(offer_id, delivery_link=None)
        if updated:
            await state.clear()
            await callback.message.edit_text(
                _format_live_offer_edit_summary(updated),
                reply_markup=get_offer_live_edit_keyboard(offer_id, updated.get("offer_type") or "offer"),
                parse_mode="HTML",
            )
            await callback.answer("✅ Скрытая ссылка удалена.")


@router.message(OfferEditStates.waiting_for_value)
async def process_offer_live_edit_value(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    offer_id = data.get("live_offer_id")
    field = data.get("live_edit_field")
    if not offer_id or not field:
        await state.clear()
        return

    offer = await db.get_offer(offer_id)
    if not offer or offer["status"] != "active" or not await _can_edit_offer(offer, message.from_user.id):
        await state.clear()
        await message.answer("❌ Объявление уже не активно или у вас нет прав на его редактирование.")
        return

    raw = (message.text or "").strip()
    if not raw or raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        await message.answer("✅ Редактирование отменено.")
        return

    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data=f"offer_live_edit:{offer_id}:back")]]
    )

    update_kwargs = {}
    if field == "title":
        update_kwargs["title"] = raw[:117] + "..." if len(raw) > 120 else raw
    elif field == "description":
        if len(raw) > 3400:
            await message.answer("❌ Описание слишком длинное (максимум 3400 символов). Сократите текст.", reply_markup=back_kb)
            return
        update_kwargs["description"] = _clean_offer_html(message.html_text or escape(raw))
    elif field == "price":
        from app.utils import validate_amount
        if offer.get("offer_type") == "request" and raw == "0":
            update_kwargs["price"] = Decimal("0")
        else:
            try:
                update_kwargs["price"] = validate_amount(raw)
            except ValueError:
                await message.answer(LEXICON_RU["err_offer_price_invalid"], reply_markup=back_kb)
                return
    elif field == "quantity":
        try:
            qty = int(raw)
            if qty <= 0:
                raise ValueError()
            update_kwargs["quantity"] = qty
        except ValueError:
            await message.answer(LEXICON_RU["err_offer_quantity_invalid"], reply_markup=back_kb)
            return
    elif field == "duration_days":
        try:
            days = int(raw)
            if days <= 0:
                raise ValueError()
            update_kwargs["duration_days"] = days
        except ValueError:
            await message.answer(LEXICON_RU["err_offer_duration_invalid"], reply_markup=back_kb)
            return
    elif field == "delivery_link":
        try:
            update_kwargs["delivery_link"] = normalize_delivery_link(raw)
        except ValueError:
            await message.answer(LEXICON_RU["err_offer_delivery_link_too_long"], reply_markup=back_kb)
            return

    # Проверяем, поместится ли новый текст в подпись фото, если пост в группе — единое сообщение с фото
    candidate = dict(offer)
    if "title" in update_kwargs:
        candidate["title"] = update_kwargs["title"]
    if "description" in update_kwargs:
        candidate["description"] = update_kwargs["description"]
    if "price" in update_kwargs:
        candidate["price"] = update_kwargs["price"]
    if "quantity" in update_kwargs:
        candidate["quantity"] = update_kwargs["quantity"]

    updated = await db.update_offer_fields(offer_id, **update_kwargs)
    if not updated:
        await state.clear()
        await message.answer("❌ Не удалось обновить объявление.")
        return

    if field == "delivery_link":
        await state.clear()
        await message.answer(
            f"✅ <b>Скрытая ссылка обновлена!</b> Новые покупатели получат её сразу после оплаты (в группе она не отображается).\n\n{_format_live_offer_edit_summary(updated)}",
            reply_markup=get_offer_live_edit_keyboard(offer_id, updated.get("offer_type") or "offer"),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return

    ok, err = await _sync_offer_group_message(bot, updated)
    if not ok and err == "caption_too_long":
        # Откатываем текст в БД, чтобы пост в группе и БД оставались синхронными
        await db.update_offer_fields(
            offer_id,
            title=offer["title"],
            description=offer.get("description"),
        )
        await message.answer(
            "⚠️ Для поста с подписью к фото общий текст карточки не может превышать 1024 символа. "
            "Пожалуйста, немного сократите текст и отправьте снова:",
            reply_markup=back_kb,
        )
        return

    await state.clear()
    note = "✅ <b>Объявление обновлено и в базе, и в группе!</b>" if ok else "✅ Объявление обновлено в базе (пост в группе не удалось отредактировать)."
    await message.answer(
        f"{note}\n\n{_format_live_offer_edit_summary(updated)}",
        reply_markup=get_offer_live_edit_keyboard(offer_id, updated.get("offer_type") or "offer"),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


# =============================================================================
# ОТКЛИК НА ЗАПРОС (🔎 ЗАПРОС) И ПОДТВЕРЖДЕНИЕ ИСПОЛНИТЕЛЯ АВТОРОМ
# =============================================================================

@router.callback_query(OfferAction.filter(F.action == "respond"))
async def process_request_respond(callback: CallbackQuery, callback_data: OfferAction, bot: Bot):
    """Участник нажал «🙋 Откликнуться» под постом-запросом в группе."""
    responder_tg_id = callback.from_user.id
    offer_id = callback_data.offer_id

    responder = await db.get_user(telegram_id=responder_tg_id)
    if not responder:
        await callback.answer("❌ Сначала запустите бота в личных сообщениях (/start)!", show_alert=True)
        return

    offer = await db.get_offer(offer_id)
    if not offer:
        await callback.answer(LEXICON_RU["err_offer_not_found"], show_alert=True)
        return
    if offer["status"] == "sold":
        await callback.answer("ℹ️ По этому запросу исполнитель уже найден.", show_alert=True)
        return
    if offer["status"] == "cancelled":
        await callback.answer("❌ Этот запрос снят с публикации.", show_alert=True)
        return
    if offer.get("expires_at"):
        from datetime import datetime, timezone
        if datetime.now(timezone.utc) > offer["expires_at"]:
            await callback.answer("❌ Срок действия этого запроса истёк.", show_alert=True)
            return
    if offer["seller_telegram_id"] == responder_tg_id:
        await callback.answer("❌ Вы не можете откликнуться на собственный запрос!", show_alert=True)
        return

    author_tg_id = offer["seller_telegram_id"]
    author_username = escape(offer.get("seller_username") or f"id{author_tg_id}")
    responder_username = escape(responder.get("username") or callback.from_user.username or f"id{responder_tg_id}")
    escaped_title = escape(offer["title"] or "")
    price = Decimal(str(offer.get("price") or 0))

    if price > 0:
        accept_label = f"✅ Выбрать @{responder_username} и перевести {format_amount(price)} {CURRENCY_SYMBOL}"
        extra_hint = (
            f"Вы можете сначала списаться с @{responder_username} в личке и обсудить детали, "
            f"а когда договоритесь — нажмите кнопку ниже, чтобы закрыть запрос и перевести <b>{format_amount(price)} {CURRENCY_SYMBOL}</b>:"
        )
    else:
        accept_label = f"✅ Выбрать @{responder_username} (закрыть запрос)"
        extra_hint = (
            f"Спишитесь с @{responder_username} в личке, чтобы договориться об условиях "
            f"(отблагодарить можно через <code>/send @{responder_username} сумма</code>), или закройте запрос кнопкой ниже:"
        )

    dm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=accept_label, callback_data=f"req_accept:{offer_id}:{responder_tg_id}")],
        [InlineKeyboardButton(text="❌ Не подходит", callback_data=f"req_decline:{offer_id}:{responder_tg_id}")],
    ])
    dm_text = (
        f"🙋 <b>Новый отклик на ваш запрос «{escaped_title}»!</b>\n\n"
        f"Готов(а) помочь: @{responder_username}\n\n"
        f"{extra_hint}"
    )

    author_notified = True
    try:
        await bot.send_message(chat_id=author_tg_id, text=dm_text, reply_markup=dm_kb, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Could not notify request author {author_tg_id}: {e}")
        author_notified = False

    if author_notified:
        await callback.answer(
            f"✅ Ваш отклик отправлен автору @{offer.get('seller_username') or author_tg_id}! Можете также написать в ЛС.",
            show_alert=True,
        )
        try:
            await bot.send_message(
                chat_id=responder_tg_id,
                text=(
                    f"🙋 Вы откликнулись на запрос <b>«{escaped_title}»</b> от @{author_username}.\n"
                    f"Автор получил уведомление — вы можете написать ему напрямую в личку, чтобы обсудить детали!"
                ),
                parse_mode="HTML",
            )
        except Exception:
            pass
    else:
        await callback.answer(
            f"⚠️ Не удалось написать автору в ЛС. Напишите @{offer.get('seller_username') or author_tg_id} напрямую!",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("req_decline:"))
async def process_request_decline(callback: CallbackQuery):
    try:
        await callback.message.edit_text(
            "👌 Отклик отклонён. Запрос остаётся открытым в группе для других участников.",
            reply_markup=None,
        )
    except TelegramBadRequest:
        pass
    await callback.answer("Отклик скрыт")


@router.callback_query(F.data.startswith("req_accept:"))
async def process_request_accept(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    if len(parts) != 3 or not (parts[1].isdigit() and parts[2].isdigit()):
        await callback.answer()
        return

    offer_id = int(parts[1])
    responder_tg_id = int(parts[2])
    author_tg_id = callback.from_user.id

    try:
        res = await db.execute_request_fulfillment(offer_id, author_tg_id, responder_tg_id)
    except ValueError as e:
        err = str(e)
        if err == "insufficient_funds":
            await callback.answer(LEXICON_RU["err_offer_insufficient_funds"], show_alert=True)
        elif err == "offer_already_sold":
            await callback.answer("ℹ️ По этому запросу исполнитель уже выбран.", show_alert=True)
        elif err == "offer_already_cancelled":
            await callback.answer("❌ Этот запрос уже снят с публикации.", show_alert=True)
        elif err == "offer_expired":
            await callback.answer("❌ Срок действия этого запроса истёк.", show_alert=True)
        elif err == "not_request_author":
            await callback.answer("❌ Подтвердить исполнителя может только автор запроса.", show_alert=True)
        else:
            logger.error(f"Request fulfillment error: {err}")
            await callback.answer("❌ Не удалось подтвердить исполнителя.", show_alert=True)
        return
    except Exception as e:
        logger.error(f"Unexpected request fulfillment error: {e}", exc_info=True)
        await callback.answer("❌ Произошла непредвиденная ошибка.", show_alert=True)
        return

    offer = res["offer"]
    author = res["author"]
    responder = res["responder"]
    price = res["price"]
    remaining_qty = res["remaining_quantity"]

    author_username = escape(author.get("username") or f"id{author['telegram_id']}")
    responder_username = escape(responder.get("username") or f"id{responder['telegram_id']}")
    escaped_title = escape(offer["title"] or "")
    budget_label = _format_budget_label(price)

    # Обновляем пост в группе
    chat_id = offer.get("chat_id")
    message_id = offer.get("message_id")
    if chat_id and message_id:
        if remaining_qty > 0:
            full_offer = await db.get_offer(offer_id)
            if full_offer:
                await _sync_offer_group_message(bot, full_offer)
        else:
            fulfilled_text = LEXICON_RU["msg_request_card_fulfilled"].format(
                title=escaped_title,
                author_username=author_username,
                responder_username=responder_username,
                budget_label=budget_label,
            )
            try:
                if offer.get("photo_id"):
                    try:
                        await bot.edit_message_caption(
                            chat_id=chat_id,
                            message_id=message_id,
                            caption=fulfilled_text,
                            parse_mode="HTML",
                            reply_markup=None,
                        )
                    except TelegramBadRequest as e:
                        if "there is no caption" in str(e).lower():
                            await bot.edit_message_text(
                                chat_id=chat_id,
                                message_id=message_id,
                                text=fulfilled_text,
                                parse_mode="HTML",
                                reply_markup=None,
                            )
                else:
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=fulfilled_text,
                        parse_mode="HTML",
                        reply_markup=None,
                    )
            except Exception as e:
                logger.warning(f"Could not update fulfilled request message in group: {e}")

    # Обновляем сообщение в ЛС автора
    pay_note = (
        f"💰 Переведено <b>{format_amount(price)} {CURRENCY_SYMBOL}</b> пользователю @{responder_username}."
        if price > 0
        else f"🤝 Вознаграждение по договорённости (перевести можно через <code>/send @{responder_username} сумма</code>)."
    )
    try:
        author_kb = (
            get_deal_confirm_button_keyboard(res["transaction_id"])
            if res.get("transaction_id")
            else None
        )
        await callback.message.edit_text(
            f"✅ <b>Исполнитель по запросу «{escaped_title}» подтверждён!</b>\n\n"
            f"👤 Исполнитель: @{responder_username}\n"
            f"{pay_note}\n"
            f"Пост в группе обновлён.",
            parse_mode="HTML",
            reply_markup=author_kb,
        )
    except TelegramBadRequest:
        pass
    await callback.answer("✅ Исполнитель подтверждён!")

    # Уведомляем исполнителя в ЛС
    resp_pay_note = (
        f"💰 Вам начислено: <b>{format_amount(price)} {CURRENCY_SYMBOL}</b>"
        if price > 0
        else "🤝 Вознаграждение — по договорённости с автором."
    )
    try:
        await bot.send_message(
            chat_id=responder["telegram_id"],
            text=(
                f"🎉 <b>Автор @{author_username} выбрал вас исполнителем по запросу «{escaped_title}»!</b>\n"
                f"{resp_pay_note}\n\n"
                f"Свяжитесь с @{author_username} в личных сообщениях, чтобы договориться о встрече."
            ),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"Could not notify accepted responder {responder['telegram_id']}: {e}")

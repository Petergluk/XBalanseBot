# app/handlers/deal_handlers.py
"""Закрытие полученных покупок («Вам должны предоставить») и публикация отзывов с бонусом по хэштегу."""
import html
import logging
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji

from app.callbacks import DealAction, ReputationAction
from app.config import CURRENCY_SYMBOL, MAIN_GROUP_ID
from app.database import db
from app.keyboards import (
    get_back_to_menu_keyboard,
    get_deal_done_keyboard,
    get_deal_review_cancel_keyboard,
    get_offer_reviews_keyboard,
    get_pending_deals_keyboard,
    get_profile_card_keyboard,
    get_review_group_keyboard,
)
from app.services.media_cards import safe_edit_or_replace_text
from app.services.offer_delivery import format_delivery_block_html
from app.services.deal_reviews import (
    MAX_REVIEW_CHARS,
    build_telegram_post_url,
    format_buyer_label,
    format_offer_reviews_text,
    format_profile_card_text,
    format_review_group_post,
    format_seller_label,
    normalize_hashtag,
    validate_review_text,
)

PROFILE_REVIEWS_PAGE_SIZE = 5
_CACHED_BOT_USERNAME: str | None = None


async def get_bot_username_cached(bot: Bot) -> str | None:
    """Возвращает username бота с однократным запросом к Telegram API."""
    global _CACHED_BOT_USERNAME
    if _CACHED_BOT_USERNAME:
        return _CACHED_BOT_USERNAME
    try:
        me = await bot.get_me()
        if me and me.username:
            _CACHED_BOT_USERNAME = me.username
            return _CACHED_BOT_USERNAME
    except Exception as e:
        logger.debug(f"Could not fetch bot username for deep-links: {e}")
    return None
from app.states import DealReviewStates
from app.utils import format_amount

logger = logging.getLogger(__name__)
router = Router()


def _format_reward_label(rule: dict | None) -> str | None:
    if not rule:
        return None
    reward = Decimal(str(rule.get("reward") or 0))
    if reward <= 0:
        return None
    return f"+{format_amount(reward)} {CURRENCY_SYMBOL}"


@router.callback_query(DealAction.filter(F.action == "list"))
async def process_deals_list(callback: CallbackQuery, state: FSMContext):
    """Показывает список активных (незакрытых) покупок с кнопками «✅ Получено»."""
    await state.clear()
    deals = await db.get_buyer_pending_deals(callback.from_user.id, limit=15)
    if not deals:
        text = "📥 <b>Мои покупки</b>\n\nУ вас нет незакрытых покупок — всё уже отмечено как полученное ✅"
        kb = get_back_to_menu_keyboard()
    else:
        lines = [
            "📥 <b>Вам должны предоставить</b>",
            "",
            "Когда получите услугу или товар, нажмите «✅ Получено» — сделка закроется и исчезнет из списка.",
            "",
        ]
        for idx, d in enumerate(deals, 1):
            seller = format_seller_label(d.get("seller_username"), d.get("seller_telegram_id"))
            title = html.escape(d.get("title") or "Товар на бирже")
            price = format_amount(Decimal(str(d.get("price") or 0)))
            lines.append(f"{idx}. «{title}» от {seller} — <b>{price} {CURRENCY_SYMBOL}</b>")
            if (d.get("delivery_link") or "").strip():
                lines.append(f"   🔗 {format_delivery_block_html(d.get('delivery_link'))}")
        text = "\n".join(lines)
        kb = get_pending_deals_keyboard(deals)
    await safe_edit_or_replace_text(callback, text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(DealAction.filter(F.action == "done"))
async def process_deal_done(callback: CallbackQuery, callback_data: DealAction, bot: Bot, state: FSMContext):
    """Отмечает покупку как полученную и предлагает оставить отзыв."""
    await state.clear()
    tx_id = callback_data.tx_id
    deal = await db.mark_deal_fulfilled(tx_id, callback.from_user.id)
    if not deal:
        existing = await db.get_purchase_deal(tx_id)
        if existing and existing.get("buyer_telegram_id") == callback.from_user.id and existing.get("fulfilled_at"):
            already_reviewed = await db.has_deal_review(tx_id)
            if already_reviewed:
                await callback.answer("ℹ️ Эта сделка уже закрыта, отзыв оставлен.", show_alert=True)
                return
            deal = existing
        else:
            await callback.answer("❌ Сделка не найдена или недоступна.", show_alert=True)
            return
    else:
        # Уведомляем продавца только при первом закрытии
        seller_tg = deal.get("seller_telegram_id")
        if seller_tg:
            buyer_label = format_buyer_label(
                callback.from_user.username,
                callback.from_user.full_name,
                callback.from_user.id,
            )
            title = html.escape(deal.get("title") or "Товар на бирже")
            try:
                await bot.send_message(
                    chat_id=seller_tg,
                    text=(
                        f"✅ <b>Сделка завершена!</b>\n"
                        f"Покупатель {buyer_label} подтвердил получение «{title}»."
                    ),
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.warning(f"Could not notify seller {seller_tg} about fulfilled deal {tx_id}: {e}")

    feedback_rule = await db.get_feedback_tag_rule()
    reward_label = _format_reward_label(feedback_rule)
    title = html.escape(deal.get("title") or "Товар на бирже")
    seller = format_seller_label(deal.get("seller_username"), deal.get("seller_telegram_id"))

    if feedback_rule and Decimal(str(feedback_rule.get("reward") or 0)) > 0:
        hashtag = normalize_hashtag(feedback_rule.get("hashtag", "feedback")) or "feedback"
        reward_str = format_amount(Decimal(str(feedback_rule["reward"])))
        promo = (
            f"\n\nНапишете пару слов о том, как всё прошло? "
            f"Опубликуем отзыв в топике с <code>#{hashtag}</code> "
            f"и начислим бонус <b>+{reward_str} {CURRENCY_SYMBOL}</b> (по правилам сообщества)."
        )
    else:
        promo = "\n\nНапишете пару слов о том, как всё прошло? Это поможет другим участникам сообщества."

    text = f"✅ <b>Сделка закрыта:</b> «{title}» от {seller}{promo}"
    kb = get_deal_done_keyboard(tx_id, reward_label=reward_label)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer("Сделка закрыта ✅")


@router.callback_query(DealAction.filter(F.action == "skip"))
async def process_deal_skip(callback: CallbackQuery, state: FSMContext):
    """Пропуск отзыва и возврат в главное меню."""
    await state.clear()
    from app.handlers.user_commands import show_main_menu
    await show_main_menu(callback)


@router.callback_query(DealAction.filter(F.action == "rev"))
async def process_deal_review_start(callback: CallbackQuery, callback_data: DealAction, state: FSMContext):
    """Запрашивает текст отзыва для закрытой сделки."""
    tx_id = callback_data.tx_id
    deal = await db.get_purchase_deal(tx_id)
    if not deal or deal.get("buyer_telegram_id") != callback.from_user.id:
        await callback.answer("❌ Сделка не найдена.", show_alert=True)
        return
    if await db.has_deal_review(tx_id):
        await callback.answer("ℹ️ Вы уже оставили отзыв по этой сделке.", show_alert=True)
        return

    feedback_rule = await db.get_feedback_tag_rule()
    min_chars = int(feedback_rule.get("min_chars") or 0) if feedback_rule else 0
    hashtag = normalize_hashtag(feedback_rule.get("hashtag", "feedback")) if feedback_rule else "feedback"
    reward_line = ""
    if feedback_rule and Decimal(str(feedback_rule.get("reward") or 0)) > 0:
        reward_str = format_amount(Decimal(str(feedback_rule["reward"])))
        reward_line = f"\n🎁 Бонус за отзыв: <b>+{reward_str} {CURRENCY_SYMBOL}</b> (с учётом лимита правила #{hashtag})."

    min_line = f"\n📏 Минимум: <b>{min_chars}</b> симв." if min_chars > 0 else ""
    title = html.escape(deal.get("title") or "Товар на бирже")
    prompt = (
        f"📝 <b>Отзыв о «{title}»</b>\n\n"
        f"Напишите одним сообщением пару слов о вашем опыте — бот сохранит отзыв "
        f"и опубликует его в группе с тегом <code>#{hashtag}</code>."
        f"{min_line}{reward_line}"
    )
    await state.set_state(DealReviewStates.waiting_for_text)
    await state.update_data(tx_id=tx_id)
    kb = get_deal_review_cancel_keyboard(tx_id)
    try:
        await callback.message.edit_text(prompt, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(prompt, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@router.callback_query(DealAction.filter(F.action == "rev_cancel"))
async def process_deal_review_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена написания отзыва и возврат в главное меню."""
    await state.clear()
    from app.handlers.user_commands import show_main_menu
    await show_main_menu(callback)


@router.message(DealReviewStates.waiting_for_text, F.chat.type == "private")
async def process_deal_review_text(message: Message, state: FSMContext, bot: Bot):
    """Принимает текст отзыва, сохраняет в БД, публикует в топик фидбэков и начисляет бонус."""
    data = await state.get_data()
    tx_id = int(data.get("tx_id") or 0)
    deal = await db.get_purchase_deal(tx_id)
    if not deal or deal.get("buyer_telegram_id") != message.from_user.id:
        await state.clear()
        await message.answer("❌ Сделка не найдена.", reply_markup=get_back_to_menu_keyboard())
        return
    if await db.has_deal_review(tx_id):
        await state.clear()
        await message.answer("ℹ️ Вы уже оставили отзыв по этой сделке.", reply_markup=get_back_to_menu_keyboard())
        return

    feedback_rule = await db.get_feedback_tag_rule()
    min_chars = int(feedback_rule.get("min_chars") or 0) if feedback_rule else 0
    cleaned, err = validate_review_text(message.text, min_chars=min_chars, max_chars=MAX_REVIEW_CHARS)
    if err == "empty":
        await message.answer(
            "Пожалуйста, отправьте отзыв текстовым сообщением.",
            reply_markup=get_deal_review_cancel_keyboard(tx_id),
        )
        return
    if err == "too_short":
        await message.answer(
            f"Отзыв получился слишком коротким ({len(cleaned)} из {min_chars} симв.). "
            f"Допишите пару слов, пожалуйста!",
            reply_markup=get_deal_review_cancel_keyboard(tx_id),
        )
        return
    if err == "too_long":
        await message.answer(
            f"Отзыв слишком длинный (максимум {MAX_REVIEW_CHARS} симв.). Сократите его немного.",
            reply_markup=get_deal_review_cancel_keyboard(tx_id),
        )
        return

    # На случай если пользователь ещё не отметил закрытие (идемпотентно)
    if not deal.get("fulfilled_at"):
        await db.mark_deal_fulfilled(tx_id, message.from_user.id)

    hashtag = normalize_hashtag(feedback_rule.get("hashtag", "feedback")) if feedback_rule else "feedback"
    thread_id = feedback_rule.get("thread_id") if feedback_rule else None
    buyer_label = format_buyer_label(
        message.from_user.username,
        message.from_user.full_name,
        message.from_user.id,
    )
    seller_label = format_seller_label(deal.get("seller_username"), deal.get("seller_telegram_id"))
    title = deal.get("title") or "Товар на бирже"

    offer_id = deal.get("offer_id")
    offer_chat_id = deal.get("offer_chat_id")
    offer_message_id = deal.get("offer_message_id")
    offer_url = build_telegram_post_url(offer_chat_id, offer_message_id)
    seller_id = deal.get("seller_id")

    # Сначала резервируем отзыв в БД (защита от двойной отправки/накрутки)
    review_id = await db.save_deal_review(
        tx_id=tx_id,
        buyer_id=deal["buyer_id"],
        seller_id=seller_id,
        offer_title=title,
        review_text=cleaned,
        hashtag=hashtag,
        group_message_id=None,
        reward_amount=Decimal("0"),
        offer_id=offer_id,
        offer_chat_id=offer_chat_id,
        offer_message_id=offer_message_id,
    )
    await state.clear()
    if not review_id:
        await message.answer("ℹ️ Отзыв по этой сделке уже сохранён.", reply_markup=get_back_to_menu_keyboard())
        return

    # Публикуем отзыв в группу (в топик правила feedback, если указан)
    group_post = format_review_group_post(
        title=title,
        buyer_label=buyer_label,
        seller_label=seller_label,
        review_text=cleaned,
        hashtag=hashtag,
        offer_id=offer_id,
        offer_url=offer_url,
    )
    bot_username = await get_bot_username_cached(bot)
    profile_url = f"https://t.me/{bot_username}?start=profile_{seller_id}" if (bot_username and seller_id) else None
    review_kb = get_review_group_keyboard(offer_url=offer_url, profile_url=profile_url)
    sent_group_msg = None
    try:
        send_kwargs = {
            "chat_id": MAIN_GROUP_ID,
            "text": group_post,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if review_kb:
            send_kwargs["reply_markup"] = review_kb
        if thread_id and int(thread_id) > 0:
            send_kwargs["message_thread_id"] = int(thread_id)
        sent_group_msg = await bot.send_message(**send_kwargs)
    except Exception as e:
        logger.warning(f"Could not publish deal review {tx_id} to group: {e}")

    # Обновляем кнопки «Отзывы (N)» и «Профиль и отзывы (M)» на всех активных и проданных лотах продавца
    if seller_id:
        try:
            from app.handlers.offer_handlers import _refresh_seller_offer_keyboards
            await _refresh_seller_offer_keyboards(bot, int(seller_id))
        except Exception as e:
            logger.debug(f"Could not refresh seller {seller_id} offer counters: {e}")

    # Начисляем бонус напрямую по существующему правилу хэштега из БД
    awarded_amount = Decimal("0")
    reward_note = ""
    if feedback_rule:
        reward = Decimal(str(feedback_rule.get("reward") or 0))
        if reward > 0:
            reward_msg_id = sent_group_msg.message_id if sent_group_msg else -int(tx_id)
            limit_amount = int(feedback_rule.get("limit_amount") or 0)
            limit_period_days = int(feedback_rule.get("limit_period_days") if feedback_rule.get("limit_period_days") is not None else 1)
            awarded = await db.award_tag_reward_once(
                user_telegram_id=message.from_user.id,
                message_id=reward_msg_id,
                rule_id=feedback_rule["id"],
                reward=reward,
                comment=f"Бонус за #{hashtag} (отзыв о сделке)",
                limit_amount=limit_amount,
                limit_period_days=limit_period_days,
            )
            if awarded:
                awarded_amount = reward
                reward_note = f"\n🎁 Начислен бонус: <b>+{format_amount(reward)} {CURRENCY_SYMBOL}</b> (по #{hashtag})."
                if sent_group_msg:
                    emoji = feedback_rule.get("reaction") or "🏅"
                    try:
                        await bot.set_message_reaction(
                            chat_id=MAIN_GROUP_ID,
                            message_id=sent_group_msg.message_id,
                            reaction=[ReactionTypeEmoji(emoji=emoji)],
                        )
                    except Exception as e:
                        logger.debug(f"Could not react to review message: {e}")
            else:
                reward_note = "\nℹ️ Бонус не начислен: достигнут лимит по правилу или недостаточно средств в фонде."

    await db.update_deal_review_reward(
        tx_id=tx_id,
        reward_amount=awarded_amount,
        group_message_id=sent_group_msg.message_id if sent_group_msg else None,
    )

    # Уведомляем продавца об отзыве
    seller_tg = deal.get("seller_telegram_id")
    if seller_tg:
        excerpt = html.escape(cleaned if len(cleaned) <= 300 else cleaned[:297] + "...")
        try:
            await bot.send_message(
                chat_id=seller_tg,
                text=(
                    f"💬 <b>Новый отзыв на «{html.escape(title)}»</b> от {buyer_label}:\n\n"
                    f"<i>{excerpt}</i>"
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"Could not notify seller {seller_tg} about review for tx {tx_id}: {e}")

    pub_note = (
        f"и опубликован в группе с <code>#{hashtag}</code>."
        if sent_group_msg
        else "в базе (но не удалось отправить пост в группу)."
    )
    await message.answer(
        f"🙏 <b>Спасибо за отзыв!</b> Он сохранён {pub_note}{reward_note}",
        parse_mode="HTML",
        reply_markup=get_back_to_menu_keyboard(),
    )


async def show_public_profile(target: Message | CallbackQuery, user_id: int, page: int = 0):
    """Показывает публичную карточку участника (сделки, активные лоты и отзывы без приватных финансов)."""
    page = max(0, int(page))
    profile = await db.get_user_public_profile(int(user_id))
    if not profile:
        text = "Участник не найден."
        kb = get_back_to_menu_keyboard()
    else:
        total_reviews = int(profile.get("reviews_count") or 0)
        total_pages = max(1, (total_reviews + PROFILE_REVIEWS_PAGE_SIZE - 1) // PROFILE_REVIEWS_PAGE_SIZE)
        page = min(page, total_pages - 1)
        reviews = await db.get_seller_reviews(
            int(user_id),
            limit=PROFILE_REVIEWS_PAGE_SIZE,
            offset=page * PROFILE_REVIEWS_PAGE_SIZE,
        )
        text = format_profile_card_text(
            profile,
            reviews,
            page=page,
            page_size=PROFILE_REVIEWS_PAGE_SIZE,
            total_reviews=total_reviews,
            group_chat_id=MAIN_GROUP_ID,
        )
        kb = get_profile_card_keyboard(int(user_id), page=page, total_pages=total_pages)

    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


async def show_offer_reviews(target: Message | CallbackQuery, offer_id: int, page: int = 0):
    """Показывает отзывы по конкретному лоту (и ссылку на все отзывы о продавце)."""
    page = max(0, int(page))
    offer = await db.get_offer(int(offer_id))
    total_reviews = await db.get_offer_reviews_count(int(offer_id))
    total_pages = max(1, (total_reviews + PROFILE_REVIEWS_PAGE_SIZE - 1) // PROFILE_REVIEWS_PAGE_SIZE)
    page = min(page, total_pages - 1)
    reviews = await db.get_offer_reviews(
        int(offer_id),
        limit=PROFILE_REVIEWS_PAGE_SIZE,
        offset=page * PROFILE_REVIEWS_PAGE_SIZE,
    )

    if not offer and not reviews:
        text = "По этому лоту пока нет отзывов."
        kb = get_back_to_menu_keyboard()
    else:
        if offer:
            title = offer.get("title") or "Товар на бирже"
            seller_id = offer.get("seller_id")
            seller_label = format_seller_label(offer.get("seller_username"), offer.get("seller_telegram_id"))
            offer_url = build_telegram_post_url(offer.get("chat_id"), offer.get("message_id"))
        else:
            first = reviews[0]
            title = first.get("offer_title") or "Товар на бирже"
            seller_id = first.get("seller_id")
            seller_profile = await db.get_user_public_profile(int(seller_id)) if seller_id else None
            seller_label = format_seller_label(
                seller_profile.get("username") if seller_profile else None,
                seller_profile.get("telegram_id") if seller_profile else None,
            )
            offer_url = build_telegram_post_url(first.get("offer_chat_id"), first.get("offer_message_id"))

        text = format_offer_reviews_text(
            offer_title=title,
            seller_label=seller_label,
            reviews=reviews,
            offer_url=offer_url,
            page=page,
            page_size=PROFILE_REVIEWS_PAGE_SIZE,
            total_reviews=total_reviews,
            group_chat_id=MAIN_GROUP_ID,
        )
        kb = get_offer_reviews_keyboard(
            offer_id=int(offer_id),
            seller_id=int(seller_id) if seller_id else None,
            page=page,
            total_pages=total_pages,
            offer_url=offer_url,
        )

    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


@router.callback_query(ReputationAction.filter(F.action == "profile"))
async def process_reputation_profile(callback: CallbackQuery, callback_data: ReputationAction):
    await show_public_profile(callback, callback_data.target_id, page=callback_data.page)


@router.callback_query(ReputationAction.filter(F.action == "offer_revs"))
async def process_reputation_offer_reviews(callback: CallbackQuery, callback_data: ReputationAction):
    await show_offer_reviews(callback, callback_data.target_id, page=callback_data.page)

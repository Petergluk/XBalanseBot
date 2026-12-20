# app/handlers/deal_handlers.py
"""Закрытие полученных покупок («Вам должны предоставить») и публикация отзывов с бонусом по хэштегу."""
import html
import logging
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji

from app.callbacks import DealAction
from app.config import CURRENCY_SYMBOL, MAIN_GROUP_ID
from app.database import db
from app.keyboards import (
    get_back_to_menu_keyboard,
    get_deal_done_keyboard,
    get_deal_review_cancel_keyboard,
    get_pending_deals_keyboard,
)
from app.services.deal_reviews import (
    MAX_REVIEW_CHARS,
    format_buyer_label,
    format_review_group_post,
    format_seller_label,
    normalize_hashtag,
    validate_review_text,
)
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
        text = "\n".join(lines)
        kb = get_pending_deals_keyboard(deals)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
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

    # Сначала резервируем отзыв в БД (защита от двойной отправки/накрутки)
    review_id = await db.save_deal_review(
        tx_id=tx_id,
        buyer_id=deal["buyer_id"],
        seller_id=deal.get("seller_id"),
        offer_title=title,
        review_text=cleaned,
        hashtag=hashtag,
        group_message_id=None,
        reward_amount=Decimal("0"),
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
    )
    sent_group_msg = None
    try:
        send_kwargs = {"chat_id": MAIN_GROUP_ID, "text": group_post, "parse_mode": "HTML"}
        if thread_id and int(thread_id) > 0:
            send_kwargs["message_thread_id"] = int(thread_id)
        sent_group_msg = await bot.send_message(**send_kwargs)
    except Exception as e:
        logger.warning(f"Could not publish deal review {tx_id} to group: {e}")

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

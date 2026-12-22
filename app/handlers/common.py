import html
# XBalanseBot/app/handlers/common.py
# FULL FILE EMITTED: YES
# v1.5.6
# 2025-08-29 04:15:00
"""
Модуль с общими обработчиками (/start, /help, /cancel, вступление в группу).

Версия 1.5.6:
- Полностью переведена логика обработки callback_data на использование фабрик
  из `app.callbacks`, что повышает надежность и читаемость кода.
- Удалены устаревшие методы парсинга callback_data на основе строк.

Версия 1.5.5:
- В cmd_start добавлен вызов нового главного меню пользователя.
- Из cmd_start убран показ списка активностей, так как он доступен из меню.
- В cmd_help добавлено форматирование имени бота для групповой справки.
"""
import logging
from decimal import Decimal, InvalidOperation

from aiogram import Bot, F, Router
from aiogram.filters import (ChatMemberUpdatedFilter, Command, CommandObject,
                             CommandStart, StateFilter, JOIN_TRANSITION)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import any_state
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message

from app.config import CURRENCY_SYMBOL, MAIN_GROUP_ID
from app.lexicon import LEXICON_RU
from app.database import db
from app.handlers.user_commands import show_main_menu
from app.utils import ensure_user_exists, format_amount, is_admin, check_is_group_member, safe_format_template, format_help_text
from app.callbacks import GeneralAction

router = Router()
logger = logging.getLogger(__name__)


async def _credit_welcome_bonus(telegram_id: int, comment: str):
    """Обёртка для db.credit_welcome_bonus, возвращающая Decimal."""
    return await db.credit_welcome_bonus(telegram_id, comment)

@router.message(Command("cancel", ignore_case=True), StateFilter(any_state))
async def cmd_cancel(message: Message, state: FSMContext):
    """Обработчик команды /cancel для выхода из любого диалога."""
    current_state = await state.get_state()
    if current_state is None:
        if message.chat.type == 'private':
            from app.handlers.user_commands import show_main_menu
            await show_main_menu(message)
        return

    logger.info(f"User {message.from_user.id} cancelled state {current_state}")
    # Попытаемся удалить сообщения, если они были сохранены в FSM
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    if message_ids:
        try:
            await message.bot.delete_messages(chat_id=message.chat.id, message_ids=message_ids)
        except Exception as e:
            logger.warning(f"Could not delete messages in cancel dialog: {e}")

    await state.clear()
    await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
    if message.chat.type == 'private':
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)

@router.callback_query(GeneralAction.filter(F.action == "cancel_dialog"), StateFilter(any_state))
async def process_cancel_delete(callback: CallbackQuery, state: FSMContext):
    """
    Обрабатывает нажатие кнопки 'Отмена' в любом диалоге подтверждения.
    """
    # Также очищаем сообщения, если были
    data = await state.get_data()
    message_ids = data.get('message_ids', [])
    if message_ids:
        try:
            await callback.bot.delete_messages(chat_id=callback.message.chat.id, message_ids=message_ids)
        except Exception as e:
            logger.warning(f"Could not delete messages in cancel_dialog callback: {e}")

    await state.clear()
    from app.handlers.user_commands import show_main_menu
    await show_main_menu(callback)


async def send_onboarding_prompt(target: Message | CallbackQuery):
    """Отправляет экран приветствия с правилами и кнопкой «Я согласен с правилами»."""
    welcome_text_template = await db.get_setting('welcome_message_bot', LEXICON_RU["default_welcome_bot"])
    welcome_text = safe_format_template(welcome_text_template, username=target.from_user.mention_html())

    from app.keyboards import get_onboarding_keyboard
    if isinstance(target, CallbackQuery) and getattr(target, "message", None) is not None and isinstance(getattr(target, "data", None), str):
        try:
            await target.message.edit_text(welcome_text, reply_markup=get_onboarding_keyboard(), parse_mode="HTML")
        except Exception:
            await target.bot.send_message(target.from_user.id, welcome_text, reply_markup=get_onboarding_keyboard(), parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(welcome_text, reply_markup=get_onboarding_keyboard(), parse_mode="HTML")


async def _route_start_payload(target: Message | CallbackQuery, payload: str, user_is_admin: bool = False) -> bool:
    """Открывает целевой раздел бота по deep-link параметру (?start=events / activities / event_12)."""
    if not payload:
        return False

    from app.handlers.user_commands import ensure_role_bottom_keyboard
    await ensure_role_bottom_keyboard(target.bot, target.from_user.id, user_is_admin=user_is_admin)

    if payload == "events":
        from app.handlers.event_handlers import cmd_event
        await cmd_event(target)
        return True
    if payload == "activities":
        from app.handlers.activity_handlers import show_activities_list
        await show_activities_list(target)
        return True

    if payload == "help_economy":
        from app.keyboards import get_user_help_keyboard
        help_text = await format_help_text(LEXICON_RU.get("help_user_economy", LEXICON_RU["help_user"]))
        kb = get_user_help_keyboard("help_user_economy", is_admin=user_is_admin)
        if isinstance(target, CallbackQuery) and getattr(target, "message", None):
            await target.message.edit_text(help_text, reply_markup=kb, parse_mode="HTML")
        else:
            await target.answer(help_text, reply_markup=kb, parse_mode="HTML")
        return True
    if payload == "polls":
        if not user_is_admin:
            return False
        from app.handlers.poll_handlers import show_polls_menu
        await show_polls_menu(target, page=0)
        return True
    if payload.startswith("poll_"):
        raw_poll_id = payload.removeprefix("poll_").strip()
        from app.handlers.poll_handlers import show_poll_card, show_polls_menu
        if raw_poll_id.isdigit():
            await show_poll_card(target, int(raw_poll_id))
            return True
        if user_is_admin:
            await show_polls_menu(target, page=0)
            return True
        return False
    if payload.startswith("event_"):
        raw_id = payload.removeprefix("event_").strip()
        if raw_id.isdigit():
            from app.handlers.activity_handlers import show_event_card
            await show_event_card(target, int(raw_id))
            return True
        from app.handlers.event_handlers import cmd_event
        await cmd_event(target)
        return True
    if payload.startswith("act_"):
        raw_id = payload.removeprefix("act_").strip()
        if raw_id.isdigit():
            from app.handlers.activity_handlers import _send_activity_details_message
            await _send_activity_details_message(target, int(raw_id))
            return True
        from app.handlers.activity_handlers import show_activities_list
        await show_activities_list(target)
        return True
    if payload.startswith("sub_act_"):
        raw_id = payload.removeprefix("sub_act_").strip()
        if raw_id.isdigit():
            from app.config import GENERAL_ACTIVITY_ID
            from app.handlers.activity_handlers import _send_activity_details_message
            act_id = int(raw_id)
            activity = await db.get_activity(act_id)
            if not activity:
                await target.answer(LEXICON_RU["err_activity_not_found"])
                return True
            if act_id != GENERAL_ACTIVITY_ID:
                already_sub = await db.is_user_subscribed(target.from_user.id, act_id)
                if not already_sub:
                    await db.add_subscription(target.from_user.id, act_id)
                    msg_target = target.message if isinstance(target, CallbackQuery) else target
                    if msg_target:
                        await msg_target.answer(
                            f"✅ Вы подписались на <b>{html.escape(activity['name'])}</b>!\n\n"
                            f"💰 Деньги за каждое платное событие списываются автоматически в момент его начала. "
                            f"Напоминания и ссылки будут приходить сюда.",
                            parse_mode="HTML",
                        )
            await _send_activity_details_message(target, act_id)
            return True
        return False
    if payload.startswith("profile_"):
        raw_uid = payload.removeprefix("profile_").strip()
        if raw_uid.isdigit():
            from app.handlers.deal_handlers import show_public_profile
            await show_public_profile(target, int(raw_uid), page=0)
            return True
        return False
    if payload.startswith("offer_rev_"):
        raw_oid = payload.removeprefix("offer_rev_").strip()
        if raw_oid.isdigit():
            from app.handlers.deal_handlers import show_offer_reviews
            await show_offer_reviews(target, int(raw_oid), page=0)
            return True
        return False
    return False


@router.message(CommandStart(ignore_case=True), F.chat.type == "private")
async def cmd_start(message: Message, state: FSMContext, command: CommandObject = None):
    """
    Обработчик команды /start (включая deep-link переходы из еженедельной афиши).
    Новые пользователи, ещё не состоящие в группе и не принявшие правила,
    не записываются в БД до нажатия кнопки «Я согласен с правилами».
    """
    if message.from_user.is_bot:
        return

    payload = (command.args or "").strip() if command else ""
    await state.clear()
    logger.info(f"User {message.from_user.id} (@{message.from_user.username}) started bot (payload={payload!r})")

    from app.config import SUPER_ADMIN_ID
    user = await db.get_user(telegram_id=message.from_user.id)
    is_new = not bool(user)

    if is_new and message.from_user.id != SUPER_ADMIN_ID:
        is_member = await check_is_group_member(message.bot, message.from_user.id)
        if not is_member:
            closed_flag = str(await db.get_setting("closed_club_enabled", "1")).strip().lower()
            is_closed_club = closed_flag in ("1", "true", "yes")
            if is_closed_club:
                if payload.startswith("inv_"):
                    raw_token = payload[4:].strip()
                    claimed = await db.claim_user_invite(raw_token, message.from_user.id) if raw_token else None
                    if not claimed:
                        await message.answer(LEXICON_RU["msg_closed_club_decoy"], parse_mode="HTML")
                        logger.info(f"Blocked unverified user {message.from_user.id}: invalid or already claimed invite token {raw_token!r}")
                        return
                else:
                    has_claimed = await db.has_user_claimed_any_invite(message.from_user.id)
                    if not has_claimed:
                        await message.answer(LEXICON_RU["msg_closed_club_decoy"], parse_mode="HTML")
                        logger.info(f"Blocked unverified user {message.from_user.id} in closed club mode (no invite)")
                        return
            elif payload.startswith("inv_"):
                raw_token = payload[4:].strip()
                if raw_token:
                    await db.claim_user_invite(raw_token, message.from_user.id)

            if payload and not payload.startswith("inv_"):
                await state.update_data(start_payload=payload)
            await send_onboarding_prompt(message)
            logger.info(f"Sent onboarding message to new unverified user {message.from_user.id}")
            return

    await ensure_user_exists(message.from_user.id, message.from_user.username, message.from_user.is_bot)

    # Гарантируем права суперадмина при каждом /start
    if message.from_user.id == SUPER_ADMIN_ID:
        user_db = await db.get_user(telegram_id=SUPER_ADMIN_ID)
        if user_db and not user_db['is_admin']:
            await db.set_admin_status(SUPER_ADMIN_ID, True)
            logger.info(f"Super admin {SUPER_ADMIN_ID} re-promoted via /start")

    if not is_new:
        user_is_admin = bool((user and user.get("is_admin")) or message.from_user.id == SUPER_ADMIN_ID)
        if payload and await _route_start_payload(message, payload, user_is_admin=user_is_admin):
            return
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)
        return

    # Если пользователь уже был в группе, но впервые запустил бота
    if payload:
        await state.update_data(start_payload=payload)
    await send_onboarding_prompt(message)
    logger.info(f"Sent onboarding message to new user {message.from_user.id}")

async def send_invite_link(target: Message | CallbackQuery):
    """Генерирует и отправляет пользователю инвайт-ссылку в группу прямой URL-кнопкой."""
    from app.config import MAIN_GROUP_ID
    import time
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton

    user_id = target.from_user.id
    bot = target.bot
    message_to_edit = target.message if isinstance(target, CallbackQuery) else None

    # 1. Проверяем, не состоит ли пользователь уже в группе
    is_member = await check_is_group_member(bot, user_id)
    if is_member:
        text = LEXICON_RU["msg_already_group_member"]
        if message_to_edit:
            await message_to_edit.edit_reply_markup(reply_markup=None)
            await target.answer(text, show_alert=True)
        else:
            await target.answer(text)
        return

    # 2. Генерируем новую одноразовую ссылку
    try:
        expire_date = int(time.time()) + 86400  # 24 hours
        invite_link_obj = await bot.create_chat_invite_link(
            chat_id=MAIN_GROUP_ID,
            member_limit=1,
            expire_date=expire_date,
            name=f"Invite for {target.from_user.full_name}"
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_join_group"], url=invite_link_obj.invite_link))
        if message_to_edit:
            # Сохраняем исходное сообщение с приветствием и правилами, заменяя только кнопку
            await message_to_edit.edit_reply_markup(reply_markup=builder.as_markup())
        else:
            text = LEXICON_RU["msg_invite_link_ready"]
            await target.answer(text, reply_markup=builder.as_markup(), disable_web_page_preview=True)
    except Exception as e:
        logger.error(f"Failed to create invite link: {e}")
        text = LEXICON_RU["err_invite_link"]
        if message_to_edit:
            await target.answer(text, show_alert=True)
        else:
            await target.answer(text)

@router.callback_query(GeneralAction.filter(F.action == "onboarding_agree"))
async def process_onboarding_agree(callback: CallbackQuery, state: FSMContext):
    """Обработка нажатия кнопки 'Согласен': регистрирует пользователя и выдаёт инвайт-ссылку или открывает deep-link."""
    await callback.answer()
    data = await state.get_data()
    start_payload = (data.get("start_payload") or "").strip()
    await state.clear()

    await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    created_user = await db.get_user(telegram_id=callback.from_user.id)
    if created_user:
        await db.finalize_user_invite(callback.from_user.id, created_user["id"])

    is_member = await check_is_group_member(callback.bot, callback.from_user.id)
    # Если участник уже состоит в группе на момент принятия правил — начисляем велком-бонус (если ещё не получал)
    if is_member:
        credited = await _credit_welcome_bonus(callback.from_user.id, "Велком-бонус после принятия правил")
        if credited > 0:
            bonus_text_template = await db.get_setting('welcome_bonus_message', LEXICON_RU["default_welcome_bonus"])
            bot_info = await callback.bot.get_me()
            bonus_text = safe_format_template(
                bonus_text_template,
                amount=format_amount(credited),
                currency_symbol=CURRENCY_SYMBOL,
                username=html.escape(callback.from_user.full_name or callback.from_user.first_name or "Участник"),
                bot_username=bot_info.username,
            )
            welcome_thread_str = await db.get_setting("welcome_thread_id", "0")
            welcome_thread_id = int(welcome_thread_str) if welcome_thread_str and str(welcome_thread_str).isdigit() and int(welcome_thread_str) > 0 else None
            from app.handlers.user_commands import get_direct_group_url
            from app.keyboards import get_welcome_bonus_keyboard
            welcome_topic_url = get_direct_group_url(welcome_thread_id) if welcome_thread_id else None
            try:
                await callback.bot.send_message(
                    callback.from_user.id,
                    bonus_text,
                    reply_markup=get_welcome_bonus_keyboard(group_url=welcome_topic_url),
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            except Exception as e:
                logger.warning(f"Could not send welcome bonus DM after onboarding_agree to {callback.from_user.id}: {e}")

    from app.handlers.user_commands import ensure_role_bottom_keyboard
    user_is_admin = await is_admin(callback.from_user.id)
    await ensure_role_bottom_keyboard(callback.bot, callback.from_user.id, user_is_admin=user_is_admin)

    if start_payload and is_member:
        if await _route_start_payload(callback, start_payload, user_is_admin=user_is_admin):
            return

    await send_invite_link(callback)

@router.callback_query(GeneralAction.filter(F.action == "get_invite_link"))
async def process_get_invite_link(callback: CallbackQuery):
    """Обработка нажатия кнопки 'Войти в группу' из главного меню."""
    await callback.answer()
    await send_invite_link(callback)

@router.message(Command("join", "link", ignore_case=True), F.chat.type == "private")
async def cmd_join_group(message: Message):
    """Обработчик команд /join и /link для получения ссылки на группу."""
    from app.config import SUPER_ADMIN_ID
    user = await db.get_user(telegram_id=message.from_user.id)
    if not user and message.from_user.id != SUPER_ADMIN_ID:
        if not await check_is_group_member(message.bot, message.from_user.id):
            closed_flag = str(await db.get_setting("closed_club_enabled", "1")).strip().lower()
            if closed_flag in ("1", "true", "yes"):
                await message.answer(LEXICON_RU["msg_closed_club_decoy"], parse_mode="HTML")
                return
            await send_onboarding_prompt(message)
            return
    await ensure_user_exists(message.from_user.id, message.from_user.username, message.from_user.is_bot)
    await send_invite_link(message)


@router.message(Command("invite", ignore_case=True), F.chat.type == "private")
async def cmd_invite(message: Message):
    """
    Генерирует персональную ссылку-приглашение в бот.
    Для обычных участников всегда одноразовая (max_uses=1).
    Администратор может указать количество активаций: /invite 10.
    """
    import secrets
    from app.config import SUPER_ADMIN_ID

    user_id = message.from_user.id
    user = await db.get_user(telegram_id=user_id)
    is_member = await check_is_group_member(message.bot, user_id)

    if not user and not is_member and user_id != SUPER_ADMIN_ID:
        closed_flag = str(await db.get_setting("closed_club_enabled", "1")).strip().lower()
        if closed_flag in ("1", "true", "yes"):
            await message.answer(LEXICON_RU["msg_closed_club_decoy"], parse_mode="HTML")
        else:
            await message.answer(LEXICON_RU["err_invite_members_only"], parse_mode="HTML")
        return

    await ensure_user_exists(user_id, message.from_user.username, message.from_user.is_bot)
    user = await db.get_user(telegram_id=user_id)
    if not user:
        await message.answer(LEXICON_RU["err_invite_members_only"], parse_mode="HTML")
        return

    max_uses = 1
    args = (message.text or "").split()
    if len(args) > 1:
        user_is_admin = await is_admin(user_id)
        if not user_is_admin:
            await message.answer(LEXICON_RU["err_invite_multi_admin_only"], parse_mode="HTML")
            return
        raw_count = args[1].strip()
        if not raw_count.isdigit() or not (1 <= int(raw_count) <= 1000):
            await message.answer(LEXICON_RU["err_invite_invalid_count"], parse_mode="HTML")
            return
        max_uses = int(raw_count)

    token = secrets.token_urlsafe(9)
    await db.create_user_invite(user["id"], token, max_uses=max_uses)
    bot_info = await message.bot.get_me()
    invite_link = f"https://t.me/{bot_info.username}?start=inv_{token}"
    from app.utils import safe_format_template
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    if max_uses > 1:
        text = LEXICON_RU["msg_invite_created_multi"].format(invite_link=invite_link, max_uses=max_uses)
    else:
        invite_tpl = await db.get_setting("invite_message_template", LEXICON_RU["msg_invite_created"])
        text = safe_format_template(invite_tpl, invite_link=invite_link)
    invite_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=LEXICON_RU["btn_accept_invite"], url=invite_link)]
        ]
    )
    await message.answer(
        text,
        reply_markup=invite_kb,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@router.message(Command("help", ignore_case=True))
async def cmd_help(message: Message):
    """
    Обработчик команды /help.
    Показывает разную справку в зависимости от типа чата и прав пользователя.
    """
    from app.config import SUPER_ADMIN_ID
    if message.chat.type == "private" and message.from_user.id != SUPER_ADMIN_ID:
        user = await db.get_user(telegram_id=message.from_user.id)
        if not user and not await check_is_group_member(message.bot, message.from_user.id):
            closed_flag = str(await db.get_setting("closed_club_enabled", "1")).strip().lower()
            if closed_flag in ("1", "true", "yes"):
                await message.answer(LEXICON_RU["msg_closed_club_decoy"], parse_mode="HTML")
                return
    await ensure_user_exists(message.from_user.id, message.from_user.username, message.from_user.is_bot)

    if message.chat.type in ('group', 'supergroup'):
        help_text = LEXICON_RU["help_group"]
        bot_info = await message.bot.get_me()
        help_text = await format_help_text(help_text, bot_username=bot_info.username)
        await message.answer(help_text, parse_mode="HTML")
    else:
        user_is_admin = await is_admin(message.from_user.id)
        from app.handlers.user_commands import ensure_role_bottom_keyboard
        await ensure_role_bottom_keyboard(message.bot, message.from_user.id, user_is_admin=user_is_admin)
        help_text = await format_help_text(LEXICON_RU.get("help_user_main", LEXICON_RU["help_user"]))
        from app.keyboards import get_user_help_keyboard
        await message.answer(
            help_text,
            reply_markup=get_user_help_keyboard("help_user_main", is_admin=user_is_admin),
            parse_mode="HTML"
        )

@router.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def on_user_join(event: ChatMemberUpdated, bot: Bot):
    """Обработка вступления нового участника в группу."""
    logger.info(f"User {event.new_chat_member.user.id} joined chat {event.chat.id}")

    if str(event.chat.id) != str(MAIN_GROUP_ID):
        return

    new_member = event.new_chat_member.user
    if new_member.is_bot:
        logger.info(f"A bot named {new_member.full_name} ({new_member.id}) joined the main group. Ignoring.")
        return

    logger.info(f"User {new_member.full_name} ({new_member.id}) joined the main group")

    await ensure_user_exists(new_member.id, new_member.username, new_member.is_bot)
    joined_user = await db.get_user(telegram_id=new_member.id)
    if joined_user:
        await db.finalize_user_invite(new_member.id, joined_user["id"])

    welcome_thread_str = await db.get_setting("welcome_thread_id", "0")
    welcome_thread_id = (
        int(welcome_thread_str)
        if welcome_thread_str and str(welcome_thread_str).isdigit() and int(welcome_thread_str) > 0
        else None
    )
    from app.handlers.user_commands import get_direct_group_url
    from app.keyboards import get_welcome_bonus_keyboard
    welcome_topic_url = get_direct_group_url(welcome_thread_id) if welcome_thread_id else None

    credited = Decimal('0')
    try:
        bot_info = await bot.get_me()
        credited = await _credit_welcome_bonus(new_member.id, "Велком-бонус за вступление по приглашению")
        if credited > 0:
            bonus_text_template = await db.get_setting('welcome_bonus_message', LEXICON_RU["default_welcome_bonus"])
            bonus_text = safe_format_template(
                bonus_text_template,
                amount=format_amount(credited),
                currency_symbol=CURRENCY_SYMBOL,
                username=html.escape(new_member.full_name or new_member.first_name or "Участник"),
                bot_username=bot_info.username,
            )
            await bot.send_message(
                new_member.id,
                bonus_text,
                reply_markup=get_welcome_bonus_keyboard(group_url=welcome_topic_url),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
    except Exception as e:
        logger.warning(f"Could not send welcome DM to {new_member.id}: {e}")

    # Проверяем, нужно ли отправлять приветствие в саму группу (или в привязанный топик «Знакомство»)
    welcome_group_flag = str(await db.get_setting('welcome_group_enabled', '1')).strip().lower()
    if welcome_group_flag in ('1', 'true', 'yes'):
        try:
            welcome_text_template = await db.get_setting('welcome_message_group', LEXICON_RU["default_welcome_group"])
            bot_info = await bot.get_me()
            welcome_text = safe_format_template(
                welcome_text_template,
                username=new_member.mention_html(),
                bot_username=bot_info.username,
                amount=format_amount(credited),
                currency_symbol=CURRENCY_SYMBOL,
            )
            try:
                sent_welcome = await bot.send_message(
                    event.chat.id,
                    welcome_text,
                    message_thread_id=welcome_thread_id,
                    parse_mode="HTML",
                )
            except Exception:
                sent_welcome = await bot.send_message(event.chat.id, welcome_text, parse_mode="HTML")

            del_min_raw = await db.get_setting("welcome_group_delete_minutes", "0")
            try:
                del_minutes = int(del_min_raw) if del_min_raw is not None else 0
            except ValueError:
                del_minutes = 0
            if del_minutes > 0 and sent_welcome:
                import asyncio
                async def _delete_welcome_later(b: Bot, cid: int, mid: int, delay_sec: float):
                    await asyncio.sleep(delay_sec)
                    try:
                        await b.delete_message(chat_id=cid, message_id=mid)
                    except Exception:
                        pass
                asyncio.create_task(_delete_welcome_later(bot, event.chat.id, sent_welcome.message_id, float(del_minutes * 60)))
        except Exception as e:
            logger.error(f"Could not send group welcome message in chat {event.chat.id} for user {new_member.id}: {e}")
    else:
        logger.info(f"Processed join for user {new_member.id} silently (group welcome disabled).")

@router.callback_query(F.data == "already_subscribed")
async def process_already_subscribed(callback: CallbackQuery):
    """
    Обрабатывает нажатие на кнопку активности, на которую пользователь уже подписан.
    """
    await callback.answer(LEXICON_RU["msg_already_subscribed"], show_alert=False)

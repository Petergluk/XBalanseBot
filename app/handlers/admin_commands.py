# XBalanseBot/app/handlers/admin_commands.py
# FULL FILE EMITTED: YES
# v2.2.0
# 2025-08-29 04:15:00
"""
Модуль с обработчиками команд, доступных только администраторам.

Версия 2.2.0:
- Полностью переведена логика обработки callback_data на использование фабрик
  из `app.callbacks`, что повышает надежность и читаемость кода.
- Удалены устаревшие методы парсинга callback_data на основе строк.

Версия 2.1.0:
- Восстановлены обработчики команд /users, /make_admin, /remove_admin,
  /gide, /test. Теперь весь административный функционал снова доступен.
"""
import logging
from decimal import Decimal, InvalidOperation
from html import escape
from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, User, InlineKeyboardMarkup
from psycopg.rows import dict_row

from app.config import CURRENCY_SYMBOL, SUPER_ADMIN_ID
from app.lexicon import LEXICON_RU
from app.database import db
from app.handlers import activity_handlers as act_handlers
from app.handlers import event_handlers as event_handlers
from app.keyboards import (get_back_to_settings_keyboard, get_settings_keyboard)
from app.states import AdminEditStates, TagRuleCreationStates
from app.utils import (format_amount, format_help_text, format_transactions_history, is_admin)
from app.callbacks import (
    GeneralAction, ActivityAction, EventCreationAction, SettingsAction
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler

router = Router()
logger = logging.getLogger(__name__)


# --- MIDDLEWARES ---

@router.message.middleware()
async def admin_message_middleware(handler, event: Message, data):
    if not await is_admin(data['event_from_user'].id):
        await event.reply(LEXICON_RU["err_no_admin_rights"])
        return
    return await handler(event, data)


@router.callback_query.middleware()
async def admin_callback_middleware(handler, event: CallbackQuery, data):
    if not await is_admin(data['event_from_user'].id):
        await event.answer(LEXICON_RU["err_no_admin_rights_alert"], show_alert=True)
        return
    return await handler(event, data)


def _clean_template_html(raw_html: str) -> str:
    """
    Очищает HTML шаблона от случайного внешнего обрамления в <pre>, <code> или <blockquote>,
    если администратор скопировал текст из Telegram как блок кода или цитату.
    """
    if not raw_html:
        return ""
    import re
    text = raw_html.strip()
    for _ in range(3):
        if text.startswith("<pre>") and text.endswith("</pre>"):
            text = text[5:-6].strip()
        elif text.startswith("<code>") and text.endswith("</code>"):
            text = text[6:-7].strip()
        elif text.startswith("<blockquote") and text.endswith("</blockquote>"):
            text = re.sub(r"^<blockquote[^>]*>(.*)</blockquote>$", r"\1", text, flags=re.DOTALL).strip()
        else:
            break
    return text


def _to_copyable_plain_text(html_val: str) -> str:
    """Преобразует HTML-шаблон в чистый текст внутри <code> для копирования в 1 клик без цитаты."""
    import re
    import html as html_mod
    stripped = re.sub(r"<[^>]+>", "", html_val or "")
    unescaped = html_mod.unescape(stripped)
    return escape(unescaped)


# --- HELPERS ---

async def _parse_user_amount_comment(message: Message) -> tuple | None:
    from app.utils import validate_amount
    args = message.text.split()
    if len(args) < 3:
        await message.reply(LEXICON_RU["err_admin_format"].format(command=args[0]), parse_mode="HTML")
        return None
    username = args[1].lstrip('@').lower()
    try:
        amount = validate_amount(args[2])
    except ValueError:
        await message.reply(LEXICON_RU["err_admin_invalid_amount"])
        return None
    comment = ' '.join(args[3:]) if len(args) > 3 else "Операция Игровой казны"
    user = await db.get_user(username=username)
    if not user:
        await message.reply(LEXICON_RU["err_admin_user_not_found"].format(username=username))
        return None
    return user, amount, comment


async def _change_balance(
    bot: Bot, admin_user: User, target_user: dict, amount: Decimal,
    comment: str, transaction_type: str
):
    try:
        await db.change_balance(target_user['id'], amount, transaction_type, comment)
        action_word = "Начислено" if amount > 0 else "Списано"
        preposition = "на" if amount > 0 else "с"
        logger.info(f"Admin {admin_user.id} performed '{transaction_type}' for user {target_user['telegram_id']} ({target_user['username']}). Amount: {amount}, Comment: {comment}")
        await bot.send_message(admin_user.id, LEXICON_RU["msg_admin_balance_changed"].format(action_word=action_word, amount=format_amount(abs(amount)), currency_symbol=CURRENCY_SYMBOL, preposition=preposition, username=escape(target_user['username'] or str(target_user['telegram_id']))), parse_mode="HTML")
        try:
            await bot.send_message(
                target_user['telegram_id'],
                LEXICON_RU["msg_admin_notified_user"].format(
                    admin_username=escape(admin_user.username or f"user{admin_user.id}"),
                    action_word=action_word,
                    amount=format_amount(abs(amount)),
                    currency_symbol=CURRENCY_SYMBOL,
                    comment=escape(comment or "")
                ),
                parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(f"Could not send notification to user {target_user['telegram_id']}: {e}")
    except Exception as e:
        logger.error(f"Failed to change balance for user {target_user['telegram_id']}: {e}", exc_info=True)
        await bot.send_message(admin_user.id, LEXICON_RU["err_admin_operation_failed"])


# --- INFO & USER MANAGEMENT COMMANDS ---

@router.message(Command("gide", "гид", ignore_case=True), F.chat.type == "private")
async def cmd_gide(message: Message):
    from app.handlers.user_commands import ensure_role_bottom_keyboard
    await ensure_role_bottom_keyboard(message.bot, message.from_user.id, user_is_admin=True)
    from app.keyboards import get_admin_help_keyboard
    gide_text = await format_help_text(LEXICON_RU.get("help_admin_main", LEXICON_RU["gide_text"]))
    await message.answer(gide_text, reply_markup=get_admin_help_keyboard("help_admin_main"), parse_mode="HTML")

@router.message(Command("test", ignore_case=True), F.chat.type == "private")
async def cmd_test(message: Message):
    await message.answer(LEXICON_RU["test_commands"], parse_mode="HTML")

@router.message(Command("reset", ignore_case=True), F.chat.type == "private")
async def cmd_reset(message: Message):
    """Полное удаление пользователя из базы данных и возврат баланса в Игровую казну."""
    from app.config import SUPER_ADMIN_ID
    if not SUPER_ADMIN_ID or message.from_user.id != SUPER_ADMIN_ID:
        await message.reply("❌ Команда <code>/reset</code> доступна только владельцу Игровой казны (SUPER_ADMIN_ID).", parse_mode="HTML")
        return

    args = message.text.split()
    if len(args) < 2:
        await message.reply(LEXICON_RU["err_admin_reset_format"], parse_mode="HTML")
        return

    target_arg = args[1]
    user = None
    if target_arg.isdigit():
        user = await db.get_user(telegram_id=int(target_arg))
    else:
        username = target_arg.lstrip('@').lower()
        user = await db.get_user(username=username)

    if not user:
        await message.reply(LEXICON_RU["err_admin_reset_not_found"].format(target=escape(target_arg)), parse_mode="HTML")
        return

    user_id = user['id']
    telegram_id = user['telegram_id']
    username_str = f"@{user['username']}" if user['username'] else f"ID {telegram_id}"

    from app.config import SUPER_ADMIN_ID, SYSTEM_FUND_USER_ID
    if user_id == SYSTEM_FUND_USER_ID or user_id == 0:
        await message.reply(LEXICON_RU["err_admin_reset_fund"], parse_mode="HTML")
        return

    if telegram_id == SUPER_ADMIN_ID:
        await message.reply(LEXICON_RU["err_admin_reset_treasury"], parse_mode="HTML")
        return

    user_balance = Decimal(str(user['balance'] or 0))
    new_treasury_balance = None

    async with db.pool.connection() as conn:
        async with conn.transaction():
            # 1. Возвращаем остаток баланса в Игровую казну, чтобы сохранить нулевую сумму (Σ = 0)
            treasury_id = await db._get_or_create_treasury_id(conn)
            if user_id != treasury_id and user_balance != 0:
                await conn.execute(
                    "UPDATE users SET balance = balance + %s WHERE id = %s",
                    (user_balance, treasury_id)
                )

            cur = await conn.execute("SELECT balance FROM users WHERE id = %s", (treasury_id,))
            treasury_row = await cur.fetchone()
            new_treasury_balance = Decimal(str(treasury_row[0] if not isinstance(treasury_row, dict) else treasury_row['balance'])) if treasury_row else Decimal('0')

            # 2. Отвязываем пользователя от исторических транзакций (SET NULL),
            # чтобы сохранить историю переводов у контрагентов и не занижать исторический ВВП (/gdp)
            await conn.execute(
                "UPDATE transactions SET from_user_id = NULL WHERE from_user_id = %s",
                (user_id,)
            )
            await conn.execute(
                "UPDATE transactions SET to_user_id = NULL WHERE to_user_id = %s",
                (user_id,)
            )
            if user_id != treasury_id and user_balance > 0:
                await conn.execute(
                    "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment) VALUES (NULL, %s, %s, 'manual_add', %s)",
                    (treasury_id, user_balance, f"Возврат остатка в казну при /reset ({username_str})")
                )
            elif user_id != treasury_id and user_balance < 0:
                await conn.execute(
                    "INSERT INTO transactions (from_user_id, to_user_id, amount, type, comment) VALUES (%s, NULL, %s, 'manual_rem', %s)",
                    (treasury_id, abs(user_balance), f"Покрытие долга из казны при /reset ({username_str})")
                )

            # 3. Удаляем логи наград по хэштегам
            await conn.execute(
                "DELETE FROM tag_rewards_log WHERE user_telegram_id = %s",
                (telegram_id,)
            )

            # 4. Удаляем самого пользователя (зависимые записи в подписках, оверайдах и офферах удалятся каскадно)
            await conn.execute(
                "DELETE FROM users WHERE id = %s",
                (user_id,)
            )

    refund_msg = ""
    if user_balance > 0:
        refund_msg = LEXICON_RU["msg_admin_reset_refund_pos"].format(
            amount=format_amount(user_balance),
            currency_symbol=CURRENCY_SYMBOL
        )
    elif user_balance < 0:
        refund_msg = LEXICON_RU["msg_admin_reset_refund_neg"].format(
            amount=format_amount(abs(user_balance)),
            currency_symbol=CURRENCY_SYMBOL
        )

    treasury_info = ""
    if new_treasury_balance is not None:
        treasury_info = LEXICON_RU["msg_admin_reset_treasury_info"].format(
            balance=format_amount(new_treasury_balance),
            currency_symbol=CURRENCY_SYMBOL
        )

    await message.reply(
        LEXICON_RU["msg_admin_reset_success"].format(
            username_str=username_str,
            refund_msg=refund_msg,
            treasury_info=treasury_info
        ),
        parse_mode="HTML"
    )

@router.message(Command("rebalance", ignore_case=True), F.chat.type == "private")
async def cmd_rebalance(message: Message):
    """Балансировка экономики: выравнивает общую денежную массу до Σ = 0 через Игровую казну."""
    from app.config import SUPER_ADMIN_ID
    if not SUPER_ADMIN_ID or message.from_user.id != SUPER_ADMIN_ID:
        await message.reply("❌ Команда <code>/rebalance</code> доступна только владельцу Игровой казны (SUPER_ADMIN_ID).", parse_mode="HTML")
        return
    async with db.pool.connection() as conn:
        async with conn.transaction():
            treasury_id = await db._get_or_create_treasury_id(conn)
            cur = await conn.execute("SELECT COALESCE(SUM(balance), 0) as total_mass FROM users")
            total_mass_row = await cur.fetchone()
            total_mass = Decimal(str(total_mass_row[0] if not isinstance(total_mass_row, dict) else total_mass_row['total_mass']))

            if total_mass == 0:
                await message.reply(
                    LEXICON_RU["msg_admin_rebalance_already_zero"].format(currency_symbol=CURRENCY_SYMBOL),
                    parse_mode="HTML"
                )
                return

            # Корректируем баланс казны на -total_mass, чтобы компенсировать разницу
            await conn.execute(
                "UPDATE users SET balance = balance - %s WHERE id = %s",
                (total_mass, treasury_id)
            )

            cur = await conn.execute("SELECT balance FROM users WHERE id = %s", (treasury_id,))
            treasury_row = await cur.fetchone()
            new_treasury_balance = Decimal(str(treasury_row[0] if not isinstance(treasury_row, dict) else treasury_row['balance']))

    logger.warning(f"Admin {message.from_user.id} rebalanced community economy: diff={total_mass}, new_treasury={new_treasury_balance}")
    await message.reply(
        LEXICON_RU["msg_admin_rebalance_success"].format(
            total_mass=format_amount(total_mass),
            correction=format_amount(-total_mass),
            new_treasury_balance=format_amount(new_treasury_balance),
            currency_symbol=CURRENCY_SYMBOL
        ),
        parse_mode="HTML"
    )

@router.message(Command("users", ignore_case=True), F.chat.type == "private")
async def cmd_users(message: Message):
    # Loading stub for /users
    loading_msg = await message.answer("🔄 Загрузка списка пользователей...")

    total_users = await db.get_total_users_count()
    if total_users == 0:
        await loading_msg.edit_text(LEXICON_RU["msg_admin_no_users"])
        return

    page_size = 20
    total_pages = (total_users + page_size - 1) // page_size

    args = message.text.split()
    page = 1
    if len(args) > 1 and args[1].isdigit():
        page = int(args[1])
        if page < 1: page = 1
        elif page > total_pages: page = total_pages

    offset = (page - 1) * page_size
    users_page = await db.get_users_page(limit=page_size, offset=offset)

    response_parts = [LEXICON_RU["msg_admin_users_header"].format(total_users=total_users)]
    for i, user in enumerate(users_page):
        admin_mark = "👮" if user['is_admin'] else ""
        username_str = f"@{user['username']}" if user['username'] else f"ID:{user['telegram_id']}"
        response_parts.append(LEXICON_RU["msg_admin_user_row"].format(index=offset+i+1, admin_mark=admin_mark, username=username_str, balance=format_amount(user['balance']), currency_symbol=CURRENCY_SYMBOL))

    if total_pages > 1:
        if page < total_pages:
            response_parts.append(f"\n📄 Страница {page}/{total_pages}. Для следующей: <code>/users {page + 1}</code>")
        else:
            response_parts.append(f"\n📄 Страница {page}/{total_pages}.")

    await loading_msg.edit_text("".join(response_parts), parse_mode="HTML")


async def _send_user_check_card(message: Message, raw_query: str):
    cleaned = raw_query.strip()
    user = None
    if cleaned.isdigit():
        user = await db.get_user(telegram_id=int(cleaned))
    if not user:
        username = cleaned.lstrip('@').lower()
        user = await db.get_user(username=username)
    if not user:
        await message.reply(LEXICON_RU["err_admin_user_not_found"].format(username=cleaned.lstrip('@')))
        return
    async with db.pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT t.*, sender.username as sender_username, sender.telegram_id as sender_telegram_id, recipient.username as recipient_username, recipient.telegram_id as recipient_telegram_id FROM transactions t LEFT JOIN users sender ON t.from_user_id = sender.id LEFT JOIN users recipient ON t.to_user_id = recipient.id WHERE (t.to_user_id = %s OR t.from_user_id = %s) ORDER BY t.created_at DESC LIMIT 10", (user['id'], user['id']))
            transactions = await cur.fetchall()
    history_text = LEXICON_RU["msg_admin_no_transactions"]
    if transactions:
        history_text = format_transactions_history(transactions, user['id'])

    invite_tree = await db.get_user_invite_tree(user['id'])
    inviter = invite_tree.get("inviter")
    if inviter:
        inviter_label = f"@{escape(inviter['username'])}" if inviter.get("username") else f"ID <code>{inviter['telegram_id']}</code>"
    else:
        inviter_label = "—"

    invitees = invite_tree.get("invitees") or []
    invited_count = len(invitees)
    if invitees:
        invitee_labels = [
            f"@{escape(inv['username'])}" if inv.get("username") else f"ID <code>{inv['telegram_id']}</code>"
            for inv in invitees
        ]
        invited_list_str = ", ".join(invitee_labels)
    else:
        invited_list_str = "—"

    response = LEXICON_RU["msg_admin_check_user"].format(
        username=escape(user['username'] or ''),
        telegram_id=user['telegram_id'],
        balance=format_amount(user['balance']),
        currency_symbol=CURRENCY_SYMBOL,
        is_admin='Да' if user['is_admin'] else 'Нет',
        grace_credit='Использован' if user['grace_credit_used'] else 'Доступен',
        invited_by_str=inviter_label,
        invited_count=invited_count,
        invited_list_str=invited_list_str,
        transaction_count=user['transaction_count'],
        history_text=history_text
    )
    await message.answer(response, parse_mode="HTML")


@router.message(Command("check", ignore_case=True), F.chat.type == "private")
async def cmd_check(message: Message, state: FSMContext = None):
    args = (message.text or "").split()
    if len(args) < 2:
        if state is not None and getattr(message.chat, "type", "private") == "private":
            from app.keyboards import get_cancel_dialog_keyboard
            await state.set_state(AdminEditStates.waiting_for_check_username)
            await message.answer(
                "🔍 <b>Проверка участника</b>\n\n"
                "Отправьте <code>@username</code> (или Telegram ID) участника, либо <code>@fund</code> для проверки Общего фонда:",
                reply_markup=get_cancel_dialog_keyboard(),
                parse_mode="HTML",
            )
            return
        await message.reply(LEXICON_RU["err_admin_specify_username"])
        return
    if state is not None:
        await state.clear()
    await _send_user_check_card(message, args[1])


@router.message(AdminEditStates.waiting_for_check_username)
async def process_check_username_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if not raw or raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        return
    await state.clear()
    await _send_user_check_card(message, raw.split()[0])

@router.message(Command("add", ignore_case=True), F.chat.type == "private")
async def cmd_add(message: Message, bot: Bot, state: FSMContext = None):
    """Команда /add работает как полный синоним /send со счёта «Игровая казна»."""
    args = (message.text or "").split()
    if len(args) == 1 and state is not None and message.chat.type == "private":
        from app.handlers.user_commands import cmd_send
        await cmd_send(message, state, bot)
        return
    parsed = await _parse_user_amount_comment(message)
    if not parsed:
        return
    user, amount, comment = parsed
    await _change_balance(bot, message.from_user, user, amount, comment, 'manual_add')

@router.message(Command("rem", ignore_case=True), F.chat.type == "private")
async def cmd_rem(message: Message, bot: Bot):
    parsed = await _parse_user_amount_comment(message)
    if not parsed: return
    user, amount, comment = parsed
    await _change_balance(bot, message.from_user, user, -amount, comment, 'manual_rem')

@router.message(Command("pay_from_fund", "fund", "fund_pay", ignore_case=True), F.chat.type == "private")
async def cmd_fund_pay(message: Message, bot: Bot):
    """Перевод средств участнику напрямую из Фонда сообщества (id = 0)."""
    parsed = await _parse_user_amount_comment(message)
    if not parsed:
        return
    user, amount, comment = parsed
    if user['id'] == 0:
        await message.reply(LEXICON_RU["err_admin_fund_to_self"])
        return

    res = await db.transfer_from_fund(user['id'], amount, comment)
    if not res['success']:
        await message.reply(
            LEXICON_RU["err_admin_fund_insufficient"].format(
                fund_balance=format_amount(res['fund_balance']),
                currency_symbol=CURRENCY_SYMBOL
            ),
            parse_mode="HTML"
        )
        return

    logger.info(
        f"Admin {message.from_user.id} transferred {amount} from Fund to user {user['telegram_id']} (@{user['username']}). Comment: {comment}"
    )
    await message.reply(
        LEXICON_RU["msg_admin_fund_pay_success"].format(
            amount=format_amount(amount),
            currency_symbol=CURRENCY_SYMBOL,
            username=escape(user['username'] or str(user['telegram_id'])),
            new_fund_balance=format_amount(res['new_fund_balance'])
        ),
        parse_mode="HTML"
    )
    try:
        await bot.send_message(
            user['telegram_id'],
            LEXICON_RU["msg_user_fund_pay_received"].format(
                amount=format_amount(amount),
                currency_symbol=CURRENCY_SYMBOL,
                comment=escape(comment or '')
            ),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Could not send fund payment notification to user {user['telegram_id']}: {e}")

async def _toggle_admin(message: Message, make_admin: bool):
    if message.from_user.id != SUPER_ADMIN_ID:
        await message.reply(LEXICON_RU["err_admin_only_super"])
        return
    args = message.text.split()
    if len(args) < 2:
        await message.reply(LEXICON_RU["err_admin_format_username"].format(command=args[0]))
        return
    username = args[1].lstrip('@').lower()
    user = await db.get_user(username=username)
    if not user:
        await message.reply(LEXICON_RU["err_admin_user_not_found"].format(username=username))
        return
    if user['telegram_id'] == SUPER_ADMIN_ID and not make_admin:
        await message.reply(LEXICON_RU["err_admin_cannot_demote_super"])
        return
    if user['is_admin'] == make_admin:
        status = "уже является" if make_admin else "не является"
        await message.reply(LEXICON_RU["msg_admin_status_already_set"].format(username=username, status=status))
        return
    await db.set_admin_status(user['telegram_id'], is_admin=make_admin)
    try:
        from aiogram.types import BotCommand, BotCommandScopeChat
        from app.handlers.user_commands import ensure_role_bottom_keyboard
        target_id = int(user['telegram_id'])
        if make_admin:
            admin_commands = [
                BotCommand(command="menu", description="🤖 Главное меню"),
                BotCommand(command="invite", description="🎟 Создать приглашение (инвайт)"),
                BotCommand(command="check", description="🔍 Проверить участника"),
                BotCommand(command="remind", description="🔔 Настройка напоминаний"),
                BotCommand(command="settings", description="⚙️ Настройки бота"),
                BotCommand(command="status", description="🩺 Статус системы"),
            ]
            await message.bot.set_my_commands(admin_commands, scope=BotCommandScopeChat(chat_id=target_id))
        else:
            await message.bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=target_id))
        await ensure_role_bottom_keyboard(message.bot, target_id, user_is_admin=make_admin, force=True)
    except Exception as e:
        logger.debug(f"Could not update commands/keyboard for toggled admin {user['telegram_id']}: {e}")
    action = "назначен" if make_admin else "сняты права"
    await message.answer(LEXICON_RU["msg_admin_status_changed"].format(username=username, action=action))

@router.message(Command("make_admin", ignore_case=True), F.chat.type == "private")
async def cmd_make_admin(message: Message):
    await _toggle_admin(message, make_admin=True)

@router.message(Command("remove_admin", ignore_case=True), F.chat.type == "private")
async def cmd_remove_admin(message: Message):
    await _toggle_admin(message, make_admin=False)

# --- SETTINGS MANAGEMENT ---

async def _build_broadcasts_settings_view(extra_note: str = "") -> tuple[str, InlineKeyboardMarkup]:
    from app.services.events_digest import WEEKDAYS_FULL_RU, WEEKDAYS_SHORT_RU
    from app.keyboards import get_broadcasts_settings_keyboard
    digest_thread_id = await db.get_setting("events_digest_thread_id", "0")
    digest_topic_status = (
        f"ID {digest_thread_id} (привязан ✅)"
        if digest_thread_id and str(digest_thread_id) != "0"
        else "Общий чат (General)"
    )
    digest_enabled = (await db.get_setting("events_digest_enabled", "0")) == "1"
    digest_status = "Включена ✅" if digest_enabled else "Выключена 🔕"
    weekday_raw = await db.get_setting("events_digest_weekday", "0")
    hour_raw = await db.get_setting("events_digest_hour", "9")
    minute_raw = await db.get_setting("events_digest_minute", "0")
    wd = int(weekday_raw) if str(weekday_raw).isdigit() and 0 <= int(weekday_raw) <= 6 else 0
    hh = int(hour_raw) if str(hour_raw).isdigit() and 0 <= int(hour_raw) <= 23 else 9
    mm = int(minute_raw) if str(minute_raw).isdigit() and 0 <= int(minute_raw) <= 59 else 0
    digest_schedule = f"{WEEKDAYS_FULL_RU[wd]}, {hh:02d}:{mm:02d} МСК"
    text = (
        "📣 <b>Рассылки</b>\n\n"
        "• <b>Рассылка пользователям</b> — отправьте сообщение всем участникам бота или подписчикам одной/нескольких активностей (сейчас или по времени).\n"
        f"• <b>Авто-афиша событий:</b> {digest_status}\n"
        f"• <b>Расписание афиши:</b> {digest_schedule}\n"
        f"• <b>Топик афиши:</b> {digest_topic_status}\n"
        "<i>(Чтобы привязать другой топик, отправьте в нём <code>/set_digest_thread</code>.)</i>"
    )
    if extra_note:
        text += extra_note
    kb = get_broadcasts_settings_keyboard(
        digest_enabled=digest_enabled,
        weekday_label=WEEKDAYS_SHORT_RU[wd],
        time_label=f"{hh:02d}:{mm:02d}",
    )
    return text, kb


async def _build_bc_picker_view(state: FSMContext) -> tuple[str, InlineKeyboardMarkup, int]:
    from app.config import GENERAL_ACTIVITY_ID
    from app.keyboards import get_broadcast_picker_keyboard
    from app.handlers.activity_handlers import resolve_broadcast_recipients
    data = await state.get_data()
    select_all = bool(data.get("bc_select_all", False))
    selected_ids = {int(x) for x in (data.get("bc_selected_ids") or [])}
    all_acts = await db.get_all_activities()
    acts = [a for a in all_acts if int(a["id"]) != int(GENERAL_ACTIVITY_ID)]
    valid_ids = {int(a["id"]) for a in acts}
    selected_ids = selected_ids & valid_ids

    if select_all:
        recipients = await resolve_broadcast_recipients(GENERAL_ACTIVITY_ID, "all")
        target_desc = "всем пользователям бота"
    elif selected_ids:
        sorted_ids = sorted(selected_ids)
        target_str = ",".join(str(x) for x in sorted_ids)
        recipients = await resolve_broadcast_recipients(sorted_ids[0], target_str)
        target_desc = f"подписчикам выбранных активностей ({len(sorted_ids)} шт.)"
    else:
        recipients = []
        target_desc = "получатели пока не выбраны"

    count = len(recipients)
    text = (
        "✉️ <b>Новая рассылка</b>\n\n"
        "Выберите получателей: <b>всем пользователям</b> либо отметьте одну или несколько активностей (повторные сообщения исключаются автоматически).\n\n"
        f"Выбрано: <b>{target_desc}</b> — <b>{count}</b> чел."
    )
    kb = get_broadcast_picker_keyboard(
        activities=acts,
        selected_ids=selected_ids,
        select_all=select_all,
        recipient_count=count,
    )
    return text, kb, count


async def _build_topics_settings_view(extra_note: str = "") -> tuple[str, InlineKeyboardMarkup]:
    from app.services.events_digest import WEEKDAYS_FULL_RU, WEEKDAYS_SHORT_RU
    from app.keyboards import get_topics_settings_keyboard

    welcome_thread_id = await db.get_setting("welcome_thread_id", "0")
    welcome_topic_status = (
        f"ID {welcome_thread_id} (привязан ✅)"
        if welcome_thread_id and str(welcome_thread_id) != "0"
        else "Общий чат (General)"
    )

    market_thread_id = await db.get_setting("market_thread_id", "0")
    market_topic_status = (
        f"ID {market_thread_id} (привязан ✅)"
        if market_thread_id and str(market_thread_id) != "0"
        else "Общий чат (General)"
    )

    digest_thread_id = await db.get_setting("events_digest_thread_id", "0")
    digest_topic_status = (
        f"ID {digest_thread_id} (привязан ✅)"
        if digest_thread_id and str(digest_thread_id) != "0"
        else "Общий чат (General)"
    )

    digest_enabled = (await db.get_setting("events_digest_enabled", "0")) == "1"
    digest_status = "Включена ✅" if digest_enabled else "Выключена 🔕"

    weekday_raw = await db.get_setting("events_digest_weekday", "0")
    hour_raw = await db.get_setting("events_digest_hour", "9")
    minute_raw = await db.get_setting("events_digest_minute", "0")
    wd = int(weekday_raw) if str(weekday_raw).isdigit() and 0 <= int(weekday_raw) <= 6 else 0
    hh = int(hour_raw) if str(hour_raw).isdigit() and 0 <= int(hour_raw) <= 23 else 9
    mm = int(minute_raw) if str(minute_raw).isdigit() and 0 <= int(minute_raw) <= 59 else 0

    digest_schedule = f"{WEEKDAYS_FULL_RU[wd]}, {hh:02d}:{mm:02d} МСК"
    text = LEXICON_RU["msg_admin_topics_status"].format(
        welcome_topic_status=welcome_topic_status,
        market_topic_status=market_topic_status,
        digest_topic_status=digest_topic_status,
        digest_status=digest_status,
        digest_schedule=digest_schedule,
    )
    if extra_note:
        text += extra_note
    kb = get_topics_settings_keyboard(
        digest_enabled=digest_enabled,
        weekday_label=WEEKDAYS_SHORT_RU[wd],
        time_label=f"{hh:02d}:{mm:02d}",
    )
    return text, kb

@router.message(Command("settings", ignore_case=True), F.chat.type == "private", StateFilter("*"))
async def cmd_settings(message: Message, state: FSMContext = None):
    if state is not None:
        await state.clear()
    from app.handlers.user_commands import ensure_role_bottom_keyboard
    await ensure_role_bottom_keyboard(message.bot, message.from_user.id, user_is_admin=True)
    keyboard = await get_settings_keyboard()
    await message.answer(LEXICON_RU["msg_admin_settings_menu"], reply_markup=keyboard, parse_mode="HTML")

@router.callback_query(SettingsAction.filter())
async def process_settings_callbacks(callback: CallbackQuery, state: FSMContext, callback_data: SettingsAction):
    action = callback_data.action

    from app.lexicon import LEXICON_RU

    prompts = {
        "set_welcome_bonus": (LEXICON_RU["msg_admin_prompt_set_welcome_bonus"], 'welcome_bonus_amount', '1500', AdminEditStates.waiting_for_welcome_bonus),
        "set_exchange_rate": (LEXICON_RU["msg_admin_prompt_set_exchange_rate"], 'exchange_rate', '1.0', AdminEditStates.waiting_for_exchange_rate),
        "set_demurrage_rate": (LEXICON_RU["msg_admin_prompt_set_demurrage_rate"], 'demurrage_rate', '1.0', AdminEditStates.waiting_for_demurrage_rate),
        "edit_welcome_bot": (LEXICON_RU["msg_admin_prompt_edit_welcome_bot"], 'welcome_message_bot', LEXICON_RU["default_welcome_bot"], AdminEditStates.waiting_for_welcome_text),
        "edit_welcome_group": (LEXICON_RU["msg_admin_prompt_edit_welcome_group"], 'welcome_message_group', LEXICON_RU["default_welcome_group"], AdminEditStates.waiting_for_welcome_text_group),
        "edit_reminder": (LEXICON_RU["msg_admin_prompt_edit_reminder"], 'default_reminder_text', LEXICON_RU["default_reminder"], AdminEditStates.waiting_for_reminder_text),
        "edit_start_reminder": (LEXICON_RU["msg_admin_prompt_edit_start_reminder"], 'default_start_reminder_text', LEXICON_RU["default_start_reminder"], AdminEditStates.waiting_for_start_reminder_text),
        "edit_digest_template": (LEXICON_RU["msg_admin_prompt_edit_digest_template"], 'events_digest_template', LEXICON_RU["default_events_digest_template"], AdminEditStates.waiting_for_digest_template),
        "edit_invite_template": (LEXICON_RU["msg_admin_prompt_edit_invite_template"], 'invite_message_template', LEXICON_RU["msg_invite_created"], AdminEditStates.waiting_for_invite_template),
        "edit_activities_desc": (LEXICON_RU["msg_admin_prompt_edit_activities_desc"], 'activities_description', LEXICON_RU["msg_activities_default_desc"], AdminEditStates.waiting_for_activities_description),
        "edit_bonus_message": (LEXICON_RU["msg_admin_prompt_edit_bonus_message"], 'welcome_bonus_message', LEXICON_RU["default_welcome_bonus"], AdminEditStates.waiting_for_welcome_bonus_text)
    }

    template_actions = {"edit_welcome_bot", "edit_welcome_group", "edit_reminder", "edit_start_reminder", "edit_digest_template", "edit_invite_template"}

    variable_tooltips = {
        "edit_welcome_bot": ["{username}"],
        "edit_welcome_group": ["{username}", "{bot_username}"],
        "edit_reminder": ["{event_name}", "{event_description}", "{start_date}", "{start_time}", "{cost}", "{currency_symbol}", "{link}", "{reminder_minutes}"],
        "edit_start_reminder": ["{event_name}", "{event_description}", "{start_date}", "{start_time}", "{cost}", "{currency_symbol}", "{link}", "{payment_info}"],
        "edit_digest_template": ["{period}", "{events_list}"],
        "edit_invite_template": ["{invite_link}"],
        "edit_activities_desc": ["{username}"],
        "edit_bonus_message": ["{username}", "{amount}", "{currency_symbol}"]
    }

    if action in prompts:
        desc, db_key, default_val, new_state = prompts[action]
        current_val = str(await db.get_setting(db_key, default_val))

        is_rich_text = action in (
            "edit_welcome_bot", "edit_welcome_group", "edit_reminder", "edit_start_reminder",
            "edit_digest_template", "edit_invite_template", "edit_activities_desc", "edit_bonus_message"
        )
        display_val = _clean_template_html(current_val)

        if is_rich_text:
            copyable_val = _to_copyable_plain_text(display_val)
            prompt_text = LEXICON_RU["msg_admin_prompt_current_quote"].format(
                desc=desc,
                current_val=display_val,
                copyable_val=copyable_val,
            )
        elif len(display_val) > 30 or '\n' in display_val:
            prompt_text = LEXICON_RU["msg_admin_prompt_current_long"].format(desc=desc, current_val=display_val)
        else:
            prompt_text = LEXICON_RU["msg_admin_prompt_current_short"].format(desc=desc, current_val=display_val)

        if action in variable_tooltips:
            tips = " ".join([f"{t}" for t in variable_tooltips[action]])
            prompt_text += LEXICON_RU["msg_admin_prompt_variables"].format(tips=tips)

        if action == "edit_welcome_group":
            del_min_raw = await db.get_setting("welcome_group_delete_minutes", "0")
            del_min = int(del_min_raw) if str(del_min_raw).isdigit() else 0
            del_label = f"через {del_min} мин." if del_min > 0 else "Не удалять (0 мин)"
            prompt_text += f"\n\n⏱ <b>Исчезновение приветствия в группе:</b> <b>{del_label}</b>"

        await state.set_state(new_state)

        # Специальная клавиатура для бонуса с кнопкой редактирования текста
        if action == "set_welcome_bonus":
            from app.keyboards import get_welcome_bonus_setting_keyboard
            kb = await get_welcome_bonus_setting_keyboard()
        elif action == "edit_welcome_group":
            from app.keyboards import get_welcome_group_prompt_keyboard
            enabled = (await db.get_setting('welcome_group_enabled', '1')) == '1'
            del_min_raw = await db.get_setting("welcome_group_delete_minutes", "0")
            del_min = int(del_min_raw) if str(del_min_raw).isdigit() else 0
            kb = get_welcome_group_prompt_keyboard(
                enabled,
                setting_action=action,
                back_action="menu_templates",
                delete_minutes=del_min,
            )
        elif action in template_actions:
            kb = get_back_to_settings_keyboard(setting_action=action, back_action="menu_templates")
        elif action in ("set_exchange_rate", "set_demurrage_rate", "set_welcome_bonus"):
            kb = get_back_to_settings_keyboard(setting_action=action, back_action="menu_finance")
        else:
            kb = get_back_to_settings_keyboard(setting_action=action)

        await callback.message.edit_text(prompt_text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()
    elif action == "menu_finance":
        await state.clear()
        from app.keyboards import get_finance_settings_keyboard
        await callback.message.edit_text(
            "💰 <b>Финансы и экономика</b>\n\nВыберите раздел для настройки:",
            reply_markup=get_finance_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "menu_options":
        await state.clear()
        from app.keyboards import get_options_settings_keyboard
        await callback.message.edit_text(
            "⚙️ <b>Опции</b>\n\nВключение и выключение дополнительных режимов бота:",
            reply_markup=await get_options_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "menu_broadcasts":
        await state.clear()
        text, kb = await _build_broadcasts_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()

    elif action == "menu_bc_picker":
        await state.clear()
        await state.update_data(bc_select_all=False, bc_selected_ids=[])
        text, kb, _ = await _build_bc_picker_view(state)
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()

    elif action == "bc_all":
        data = await state.get_data()
        cur = bool(data.get("bc_select_all", False))
        await state.update_data(bc_select_all=not cur, bc_selected_ids=[])
        text, kb, _ = await _build_bc_picker_view(state)
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()

    elif action.startswith("bc_act_"):
        raw_id = action.replace("bc_act_", "").strip()
        if raw_id.isdigit():
            aid = int(raw_id)
            data = await state.get_data()
            selected = {int(x) for x in (data.get("bc_selected_ids") or [])}
            if aid in selected:
                selected.remove(aid)
            else:
                selected.add(aid)
            await state.update_data(bc_select_all=False, bc_selected_ids=sorted(selected))
        text, kb, _ = await _build_bc_picker_view(state)
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()

    elif action == "bc_next":
        from app.config import GENERAL_ACTIVITY_ID
        from app.states import BroadcastStates
        data = await state.get_data()
        select_all = bool(data.get("bc_select_all", False))
        selected_ids = sorted({int(x) for x in (data.get("bc_selected_ids") or [])})
        _, _, count = await _build_bc_picker_view(state)
        if not select_all and not selected_ids:
            await callback.answer("Выберите хотя бы одну активность или «Всем».", show_alert=True)
            return
        if count == 0:
            await callback.answer("Среди выбранных получателей пока нет ни одного пользователя.", show_alert=True)
            return

        if select_all:
            bc_activity_id = int(GENERAL_ACTIVITY_ID)
            target_str = "all"
            bc_label = "Всем пользователям бота"
        else:
            bc_activity_id = selected_ids[0]
            target_str = ",".join(str(x) for x in selected_ids)
            all_acts = await db.get_all_activities()
            act_map = {int(a["id"]): a["name"] for a in all_acts}
            names = [act_map.get(x, f"#{x}") for x in selected_ids]
            bc_label = ", ".join(names)

        await state.set_state(BroadcastStates.waiting_for_message)
        await state.update_data(
            activity_id=bc_activity_id,
            target_activity_ids=target_str,
            activity_name=bc_label,
            subscriber_count=count,
        )
        await callback.message.edit_text(
            LEXICON_RU["msg_broadcast_ask_message"].format(
                activity_name=bc_label,
                count=count,
            ),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "menu_templates":
        await state.clear()
        from app.keyboards import get_templates_settings_keyboard
        await callback.message.edit_text(
            LEXICON_RU["msg_admin_templates_menu"],
            reply_markup=get_templates_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()
    elif action == "menu_demurrage":
        enabled_val = await db.get_setting('demurrage_enabled', '0')
        enabled = enabled_val == '1'
        enabled_str = "Включен" if enabled else "Выключен"
        rate = float(await db.get_setting('demurrage_rate', '1.0'))
        interval = await db.get_setting('demurrage_interval_days')
        last_run = await db.get_setting('demurrage_last_run')
        status_text = LEXICON_RU["msg_admin_demurrage_status"].format(enabled=enabled_str, rate=rate, interval=interval, last_run=last_run)

        from app.keyboards import get_demurrage_settings_keyboard
        kb = await get_demurrage_settings_keyboard(enabled)
        await callback.message.edit_text(status_text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()

    elif action == "menu_tag_rules":
        await cmd_list_tag_rules(callback)
        await callback.answer()

    elif action == "menu_topics":
        text, kb = await _build_topics_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        try:
            await db.set_setting("admin_topics_msg_ref", f"{callback.message.chat.id}:{callback.message.message_id}")
        except Exception:
            pass
        await callback.answer()

    elif action == "toggle_events_digest":
        is_on = callback_data.enabled
        await db.set_setting("events_digest_enabled", "1" if is_on else "0")
        text, kb = await _build_broadcasts_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer("🔔 Авто-афиша включена!" if is_on else "🔕 Авто-афиша выключена.")

    elif action == "menu_digest_schedule":
        weekday_raw = await db.get_setting("events_digest_weekday", "0")
        hour_raw = await db.get_setting("events_digest_hour", "9")
        minute_raw = await db.get_setting("events_digest_minute", "0")
        wd = int(weekday_raw) if str(weekday_raw).isdigit() and 0 <= int(weekday_raw) <= 6 else 0
        hh = int(hour_raw) if str(hour_raw).isdigit() and 0 <= int(hour_raw) <= 23 else 9
        mm = int(minute_raw) if str(minute_raw).isdigit() and 0 <= int(minute_raw) <= 59 else 0
        from app.services.events_digest import WEEKDAYS_FULL_RU
        from app.keyboards import get_digest_schedule_keyboard
        sched_text = (
            "🗓 <b>Расписание еженедельной афиши событий</b>\n\n"
            f"Текущее время публикации: <b>{WEEKDAYS_FULL_RU[wd]}, {hh:02d}:{mm:02d} МСК</b>\n\n"
            "Выберите день недели и время ниже:"
        )
        await callback.message.edit_text(sched_text, reply_markup=get_digest_schedule_keyboard(wd), parse_mode="HTML")
        await callback.answer()

    elif action.startswith("set_digest_day_"):
        day_str = action.replace("set_digest_day_", "")
        if day_str.isdigit() and 0 <= int(day_str) <= 6:
            await db.set_setting("events_digest_weekday", day_str)
            wd = int(day_str)
            hour_raw = await db.get_setting("events_digest_hour", "9")
            minute_raw = await db.get_setting("events_digest_minute", "0")
            hh = int(hour_raw) if str(hour_raw).isdigit() and 0 <= int(hour_raw) <= 23 else 9
            mm = int(minute_raw) if str(minute_raw).isdigit() and 0 <= int(minute_raw) <= 59 else 0
            from app.services.events_digest import WEEKDAYS_FULL_RU
            from app.keyboards import get_digest_schedule_keyboard
            sched_text = (
                "🗓 <b>Расписание еженедельной афиши событий</b>\n\n"
                f"Текущее время публикации: <b>{WEEKDAYS_FULL_RU[wd]}, {hh:02d}:{mm:02d} МСК</b>\n\n"
                "Выберите день недели и время ниже:"
            )
            await callback.message.edit_text(sched_text, reply_markup=get_digest_schedule_keyboard(wd), parse_mode="HTML")
            await callback.answer(f"✅ День установлен: {WEEKDAYS_FULL_RU[wd]}")
        else:
            await callback.answer("Некорректный день недели.")

    elif action.startswith("set_digest_time_"):
        hhmm = action.replace("set_digest_time_", "")
        if len(hhmm) == 4 and hhmm.isdigit():
            hh = int(hhmm[:2])
            mm = int(hhmm[2:])
            await db.set_setting("events_digest_hour", str(hh))
            await db.set_setting("events_digest_minute", str(mm))
            text, kb = await _build_broadcasts_settings_view()
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
            await callback.answer(f"✅ Время публикации: {hh:02d}:{mm:02d} МСК")
        else:
            await callback.answer("Некорректное время.")

    elif action == "prompt_digest_time":
        await state.set_state(AdminEditStates.waiting_for_digest_time)
        from app.keyboards import get_cancel_dialog_keyboard
        await callback.message.edit_text(
            LEXICON_RU["msg_admin_prompt_digest_time"],
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "post_digest_now":
        from app.services.events_digest import publish_weekly_events_digest
        res = await publish_weekly_events_digest(callback.bot, force=True)
        if res.get("ok"):
            pin_note = " и закреплено" if res.get("pinned") else " (без закрепа — проверьте права бота)"
            await callback.answer(
                f"✅ Опубликовано событий: {res['events_count']}{pin_note}!",
                show_alert=True,
            )
        elif res.get("reason") == "no_events":
            await callback.answer("ℹ️ На ближайшие 7 дней нет предстоящих событий.", show_alert=True)
        elif res.get("reason") == "no_main_group":
            await callback.answer("❌ MAIN_GROUP_ID не настроен в окружении бота.", show_alert=True)
        else:
            await callback.answer(f"❌ Не удалось опубликовать: {res.get('reason')}", show_alert=True)

    elif action == "menu_bonus_source" or action.startswith("set_bonus_source_"):
        if action.startswith("set_bonus_source_"):
            new_mode = action.replace("set_bonus_source_", "")
            await db.set_setting("bonus_source_mode", new_mode)
            current_mode = new_mode
            await callback.answer("✅ Источник бонусов обновлён!")
        else:
            current_mode = await db.get_setting("bonus_source_mode", "stepwise")
            await callback.answer()

        mode_labels = {
            "treasury": "👑 Сразу из Игровой казны (SUPER_ADMIN_ID)",
            "monarch": "👑 Сразу из Игровой казны (SUPER_ADMIN_ID)",
            "fund": "🏛 Только из Общего фонда (id=0)",
            "stepwise": "🔄 Ступенчато: сначала Общий фонд (id=0), затем Игровая казна",
        }
        mode_label = mode_labels.get(current_mode, mode_labels["stepwise"])
        text = LEXICON_RU["msg_admin_bonus_source_status"].format(mode_label=mode_label)
        from app.keyboards import get_bonus_source_settings_keyboard
        kb = get_bonus_source_settings_keyboard(current_mode)
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

    elif action == "reset_market_thread":
        await db.set_setting("market_thread_id", "0")
        await callback.answer(LEXICON_RU["msg_admin_topics_reset_success"])
        text, kb = await _build_topics_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

    elif action == "reset_digest_thread":
        await db.set_setting("events_digest_thread_id", "0")
        await callback.answer(LEXICON_RU["msg_admin_digest_thread_reset_success"])
        text, kb = await _build_topics_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    elif action == "reset_welcome_thread":
        await db.set_setting("welcome_thread_id", "0")
        await callback.answer(LEXICON_RU["msg_admin_welcome_thread_reset_success"])
        text, kb = await _build_topics_settings_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

    elif action.startswith("reset_"):
        setting_key = action.replace("reset_", "")
        if setting_key in prompts:
            desc, db_key, default_val, _ = prompts[setting_key]
            await db.set_setting(db_key, default_val)
            await callback.answer(LEXICON_RU["msg_admin_setting_reset_success"], show_alert=True)
            await state.clear()
            if setting_key in template_actions:
                from app.keyboards import get_templates_settings_keyboard
                await callback.message.edit_text(
                    LEXICON_RU["msg_admin_templates_menu"],
                    reply_markup=get_templates_settings_keyboard(),
                    parse_mode="HTML",
                )
            else:
                keyboard = await get_settings_keyboard()
                await callback.message.edit_text(LEXICON_RU["msg_admin_settings_menu"], reply_markup=keyboard, parse_mode="HTML")
        else:
            await callback.answer("Ошибка: Настройка не найдена.")

    elif action == "toggle_demurrage":
        is_on = callback_data.enabled
        await db.set_setting('demurrage_enabled', '1' if is_on else '0')

        enabled_str = "Включен" if is_on else "Выключен"
        rate = float(await db.get_setting('demurrage_rate', '1.0'))
        interval = await db.get_setting('demurrage_interval_days')
        last_run = await db.get_setting('demurrage_last_run')
        status_text = LEXICON_RU["msg_admin_demurrage_status"].format(enabled=enabled_str, rate=rate, interval=interval, last_run=last_run)

        from app.keyboards import get_demurrage_settings_keyboard
        new_keyboard = await get_demurrage_settings_keyboard(is_on)
        await callback.message.edit_text(status_text, reply_markup=new_keyboard, parse_mode="HTML")

        status_msg = 'ВКЛЮЧЕН' if is_on else 'ВЫКЛЮЧЕН'
        await callback.answer(LEXICON_RU["msg_admin_demurrage_toggled"].format(status=status_msg))
    elif action == "toggle_welcome_group":
        is_on = callback_data.enabled
        await db.set_setting('welcome_group_enabled', '1' if is_on else '0')
        del_min_raw = await db.get_setting("welcome_group_delete_minutes", "0")
        del_min = int(del_min_raw) if str(del_min_raw).isdigit() else 0
        from app.keyboards import get_welcome_group_prompt_keyboard
        new_keyboard = get_welcome_group_prompt_keyboard(
            is_on,
            setting_action="edit_welcome_group",
            back_action="menu_templates",
            delete_minutes=del_min,
        )
        await callback.message.edit_reply_markup(reply_markup=new_keyboard)
        status_text = 'ВКЛЮЧЕНО' if is_on else 'ВЫКЛЮЧЕНО'
        await callback.answer(LEXICON_RU["msg_admin_welcome_group_toggled"].format(status=status_text))
    elif action.startswith("set_welcome_del_"):
        mins_str = action.replace("set_welcome_del_", "")
        if mins_str.isdigit():
            del_min = int(mins_str)
            await db.set_setting("welcome_group_delete_minutes", str(del_min))
            enabled = (await db.get_setting('welcome_group_enabled', '1')) == '1'
            current_val = str(await db.get_setting('welcome_message_group', LEXICON_RU["default_welcome_group"]))
            display_val = _clean_template_html(current_val)
            copyable_val = _to_copyable_plain_text(display_val)
            prompt_text = LEXICON_RU["msg_admin_prompt_current_quote"].format(
                desc=LEXICON_RU["msg_admin_prompt_edit_welcome_group"],
                current_val=display_val,
                copyable_val=copyable_val,
            )
            prompt_text += LEXICON_RU["msg_admin_prompt_variables"].format(tips="{username} {bot_username}")
            del_label = f"через {del_min} мин." if del_min > 0 else "Не удалять (0 мин)"
            prompt_text += f"\n\n⏱ <b>Исчезновение приветствия в группе:</b> <b>{del_label}</b>"
            from app.keyboards import get_welcome_group_prompt_keyboard
            kb = get_welcome_group_prompt_keyboard(
                enabled,
                setting_action="edit_welcome_group",
                back_action="menu_templates",
                delete_minutes=del_min,
            )
            await state.set_state(AdminEditStates.waiting_for_welcome_text_group)
            await callback.message.edit_text(prompt_text, reply_markup=kb, parse_mode="HTML")
            await callback.answer(f"⏱ Автоудаление приветствия: {del_label}")
    elif action == "prompt_welcome_del":
        await state.set_state(AdminEditStates.waiting_for_welcome_delete_minutes)
        from app.keyboards import get_cancel_dialog_keyboard
        await callback.message.edit_text(
            "⏱ <b>Время исчезновения приветствия в группе (в минутах)</b>\n\n"
            "Введите целое число минут (например, <code>3</code> или <code>10</code>).\n"
            "Если ввести <code>0</code> — сообщение удаляться не будет.",
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()
    elif action.startswith("set_tag_del_"):
        mins_str = action.replace("set_tag_del_", "")
        if mins_str.isdigit():
            del_min = int(mins_str)
            await db.set_setting("tag_reward_delete_minutes", str(del_min))
            del_label = f"через {del_min} мин." if del_min > 0 else "Не удалять (0 мин)"
            await cmd_list_tag_rules(callback, override_del_min=del_min)
            await callback.answer(f"⏱ Автоудаление ответа бота на тэги: {del_label}")
    elif action == "prompt_tag_del":
        await state.set_state(AdminEditStates.waiting_for_tag_delete_minutes)
        from app.keyboards import get_cancel_dialog_keyboard
        await callback.message.edit_text(
            "⏱ <b>Время исчезновения ответа бота на #хэштег в группе (в минутах)</b>\n\n"
            "Введите целое число минут (по умолчанию <code>1</code>).\n"
            "Если ввести <code>0</code> — сообщение удаляться не будет.",
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "toggle_closed_club":
        is_on = bool(callback_data.enabled)
        await db.set_setting("closed_club_enabled", "1" if is_on else "0")
        from app.keyboards import get_options_settings_keyboard
        await callback.message.edit_text(
            "⚙️ <b>Опции</b>\n\nВключение и выключение дополнительных режимов бота:",
            reply_markup=await get_options_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer(
            "🔒 Закрытый режим включён (вход только по одноразовым инвайтам)"
            if is_on
            else "🔓 Закрытый режим выключен (свободный вход)"
        )

    elif action == "toggle_prepayment":
        is_on = bool(callback_data.enabled)
        await db.set_setting("prepayment_enabled", "1" if is_on else "0")
        from app.keyboards import get_options_settings_keyboard
        await callback.message.edit_text(
            "⚙️ <b>Опции</b>\n\nВключение и выключение дополнительных режимов бота:",
            reply_markup=await get_options_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer(
            "💳 Предоплата включена: доступны абонементы в активностях и оплата событий сразу."
            if is_on
            else "💳 Предоплата выключена (ранее купленные абонементы и билеты продолжат действовать).",
            show_alert=True,
        )

    elif action == "set_main_menu_photo":
        await state.set_state(AdminEditStates.waiting_for_main_menu_photo)
        from app.keyboards import get_cancel_dialog_keyboard
        from app.services.media_cards import TELEGRAM_CAPTION_LIMIT
        current_photo = (await db.get_setting("main_menu_photo_id", "") or "").strip()
        status_note = "Сейчас обложка уже установлена — новое фото заменит её.\n\n" if current_photo else ""
        await callback.message.edit_text(
            "🖼 <b>Обложка главного меню</b>\n\n"
            f"{status_note}"
            "Отправьте картинку (как <b>фото</b>, не файлом) — она будет показываться над текстом главного меню.\n\n"
            f"ℹ️ <i>Лимит подписи к фото в Telegram — {TELEGRAM_CAPTION_LIMIT} символов. "
            "Если у участника окажется очень много ближайших событий и текст превысит лимит, "
            "меню автоматически отобразится без картинки, чтобы ничего не пропало.</i>",
            reply_markup=get_cancel_dialog_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    elif action == "del_main_menu_photo":
        await db.set_setting("main_menu_photo_id", "")
        from app.keyboards import get_options_settings_keyboard
        await callback.message.edit_text(
            "⚙️ <b>Опции</b>\n\nВключение и выключение дополнительных режимов бота:",
            reply_markup=await get_options_settings_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer("Обложка главного меню удалена")

    elif action == "back_to_settings":
        await state.clear()
        keyboard = await get_settings_keyboard()
        await callback.message.edit_text(LEXICON_RU["msg_admin_settings_menu"], reply_markup=keyboard, parse_mode="HTML")
        await callback.answer()

async def _update_setting_and_finish(message: Message, state: FSMContext, key: str, value_transformer=str, validator=None):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)
        return
    try:
        if value_transformer == str:
            # Для текстовых шаблонов сохраняем HTML-разметку (ссылки, жирный текст) и снимаем случайное обрамление в <pre>/<code>
            raw_html = message.html_text or message.text or ""
            value = _clean_template_html(raw_html)
        else:
            value = value_transformer(message.text)

        if validator:
            error_msg = validator(value)
            if error_msg:
                await message.reply(LEXICON_RU["err_admin_validation"].format(error_msg=error_msg))
                return
        await db.set_setting(key, str(value))
        await message.answer(LEXICON_RU["msg_admin_setting_updated"])
        await state.clear()
        if key in ("welcome_message_bot", "welcome_message_group", "default_reminder_text", "default_start_reminder_text", "events_digest_template", "invite_message_template"):
            from app.keyboards import get_templates_settings_keyboard
            await message.answer(
                LEXICON_RU["msg_admin_templates_menu"],
                reply_markup=get_templates_settings_keyboard(),
                parse_mode="HTML",
            )
        else:
            await cmd_settings(message)
    except (ValueError, InvalidOperation):
        await message.reply(LEXICON_RU["err_admin_format_retry"])

def _validate_rate(v):
    if v < 0 or v > 100:
        return LEXICON_RU["err_admin_rate_validation"]

def _validate_non_negative(v):
    if v < 0:
        return LEXICON_RU["err_admin_negative_validation"]

def _validate_positive(v):
    if v <= 0:
        return LEXICON_RU["err_admin_positive_validation"]

@router.message(AdminEditStates.waiting_for_welcome_bonus)
async def process_welcome_bonus(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'welcome_bonus_amount', Decimal, _validate_non_negative)
@router.message(AdminEditStates.waiting_for_exchange_rate)
async def process_exchange_rate(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'exchange_rate', Decimal, _validate_positive)
@router.message(AdminEditStates.waiting_for_demurrage_rate)
async def process_demurrage_rate(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'demurrage_rate', Decimal, _validate_rate)
@router.message(AdminEditStates.waiting_for_welcome_text)
async def process_welcome_text(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'welcome_message_bot')
@router.message(AdminEditStates.waiting_for_welcome_text_group)
async def process_welcome_text_group(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'welcome_message_group')
@router.message(AdminEditStates.waiting_for_reminder_text)
async def process_reminder_text(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'default_reminder_text')

@router.message(AdminEditStates.waiting_for_start_reminder_text)
async def process_start_reminder_text(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'default_start_reminder_text')

@router.message(AdminEditStates.waiting_for_digest_template)
async def process_digest_template(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'events_digest_template')

@router.message(AdminEditStates.waiting_for_invite_template)
async def process_invite_template(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'invite_message_template')

@router.message(AdminEditStates.waiting_for_activities_description)
async def process_activities_description_update(message: Message, state: FSMContext):
    raw_html = message.html_text or message.text or ""
    value = _clean_template_html(raw_html)
    await db.set_setting('activities_description', value)
    await state.clear()
    await message.answer(LEXICON_RU["msg_admin_activities_desc_updated"])
    # Показываем результат
    from app.handlers.activity_handlers import show_activities_list
    await show_activities_list(message)

@router.message(AdminEditStates.waiting_for_welcome_bonus_text)
async def process_welcome_bonus_text(message: Message, state: FSMContext):
    await _update_setting_and_finish(message, state, 'welcome_bonus_message')


@router.message(AdminEditStates.waiting_for_digest_time)
async def process_digest_time_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)
        return

    normalized = raw.replace(".", ":").replace("-", ":")
    parts = [p.strip() for p in normalized.split(":")]
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        await message.reply(LEXICON_RU["err_admin_digest_time_format"])
        return
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        await message.reply(LEXICON_RU["err_admin_digest_time_format"])
        return

    await db.set_setting("events_digest_hour", str(hh))
    await db.set_setting("events_digest_minute", str(mm))
    await state.clear()
    text, kb = await _build_broadcasts_settings_view(
        extra_note=f"\n\n✅ <b>Время публикации обновлено:</b> {hh:02d}:{mm:02d} МСК."
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(AdminEditStates.waiting_for_welcome_delete_minutes)
async def process_welcome_delete_minutes_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)
        return
    if not raw.isdigit() or int(raw) < 0 or int(raw) > 10080:
        await message.reply("❌ Введите целое число минут от 0 до 10080 (0 — не удалять).")
        return
    del_min = int(raw)
    await db.set_setting("welcome_group_delete_minutes", str(del_min))
    await state.set_state(AdminEditStates.waiting_for_welcome_text_group)
    enabled = (await db.get_setting('welcome_group_enabled', '1')) == '1'
    current_val = str(await db.get_setting('welcome_message_group', LEXICON_RU["default_welcome_group"]))
    display_val = _clean_template_html(current_val)
    copyable_val = _to_copyable_plain_text(display_val)
    prompt_text = LEXICON_RU["msg_admin_prompt_current_quote"].format(
        desc=LEXICON_RU["msg_admin_prompt_edit_welcome_group"],
        current_val=display_val,
        copyable_val=copyable_val,
    )
    prompt_text += LEXICON_RU["msg_admin_prompt_variables"].format(tips="{username} {bot_username}")
    del_label = f"через {del_min} мин." if del_min > 0 else "Не удалять (0 мин)"
    prompt_text += f"\n\n⏱ <b>Исчезновение приветствия в группе:</b> <b>{del_label}</b>"
    from app.keyboards import get_welcome_group_prompt_keyboard
    kb = get_welcome_group_prompt_keyboard(
        enabled,
        setting_action="edit_welcome_group",
        back_action="menu_templates",
        delete_minutes=del_min,
    )
    await message.answer(prompt_text, reply_markup=kb, parse_mode="HTML")


@router.message(AdminEditStates.waiting_for_main_menu_photo, F.photo)
async def process_main_menu_photo_upload(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    photo_id = message.photo[-1].file_id
    await db.set_setting("main_menu_photo_id", photo_id)
    await state.clear()
    from app.keyboards import get_options_settings_keyboard
    await message.answer(
        "✅ Обложка главного меню сохранена!\n\n"
        "Откройте /menu, чтобы посмотреть, как она выглядит. Убрать или заменить её можно здесь же.",
        parse_mode="HTML",
    )
    await message.answer(
        "⚙️ <b>Опции</b>\n\nВключение и выключение дополнительных режимов бота:",
        reply_markup=await get_options_settings_keyboard(),
        parse_mode="HTML",
    )


@router.message(AdminEditStates.waiting_for_main_menu_photo)
async def process_main_menu_photo_invalid(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        return
    txt = (message.text or "").strip()
    if txt.lower() == "cancel" or txt.startswith("/"):
        await state.clear()
        from app.lexicon import LEXICON_RU
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    from app.keyboards import get_cancel_dialog_keyboard
    await message.answer(
        "Пожалуйста, отправьте картинку именно как <b>фото</b> (не файлом/документом) или нажмите «Отмена».",
        reply_markup=get_cancel_dialog_keyboard(),
        parse_mode="HTML",
    )


@router.message(AdminEditStates.waiting_for_tag_delete_minutes)
async def process_tag_delete_minutes_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        await show_main_menu(message)
        return
    if not raw.isdigit() or int(raw) < 0 or int(raw) > 10080:
        await message.reply("❌ Введите целое число минут от 0 до 10080 (0 — не удалять).")
        return
    del_min = int(raw)
    await db.set_setting("tag_reward_delete_minutes", str(del_min))
    await state.clear()
    await cmd_list_tag_rules(message)

# --- ACTIVITY/EVENT MANAGEMENT CALLBACKS ---

@router.callback_query(GeneralAction.filter(F.action == "admin_create_activity"))
async def process_create_activity(callback: CallbackQuery, state: FSMContext):
    await callback.answer(LEXICON_RU["msg_admin_creating_activity"])
    await act_handlers.start_activity_creation(callback.message, state)

@router.callback_query(ActivityAction.filter(F.action == "create_event_for"))
async def process_create_event_for_activity(callback: CallbackQuery, state: FSMContext, callback_data: ActivityAction):
    activity_id = callback_data.activity_id
    # Передаем activity_id в FSM-контекст для event_handlers
    await state.update_data(activity_id=activity_id)
    await event_handlers.start_event_creation_from_activity(callback, state)

@router.callback_query(ActivityAction.filter(F.action == "list_subscribers"))
async def process_list_subscribers(callback: CallbackQuery, callback_data: ActivityAction):
    activity_id = callback_data.activity_id
    activity = await db.get_activity(activity_id)
    if not activity:
        await callback.answer(LEXICON_RU["err_activity_not_found"], show_alert=True)
        return
    subscribers = await db.get_activity_subscribers(activity_id)
    text_parts = [LEXICON_RU["msg_admin_subscribers_header"].format(activity_name=activity['name'])]
    if not subscribers:
        text_parts.append(LEXICON_RU["msg_admin_no_subscribers"])
    else:
        for i, user in enumerate(subscribers, 1):
            username = f"@{user['username']}" if user['username'] else f"ID:{user['telegram_id']}"
            text_parts.append(LEXICON_RU["msg_admin_subscriber_row"].format(index=i, username=username))
    text = "".join(text_parts)
    keyboard = callback.message.reply_markup
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer(LEXICON_RU["msg_admin_subscribers_found"].format(count=len(subscribers)))


@router.message(Command("cancel_broadcast", ignore_case=True), F.chat.type == "private")
async def cmd_cancel_broadcast(message: Message, scheduler: AsyncIOScheduler = None):
    """Отменяет запланированную рассылку по ID задачи в PostgreSQL или APScheduler."""
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.reply(
            "❌ Укажите ID задачи.\nФормат: <code>/cancel_broadcast broadcast_1</code>",
            parse_mode="HTML"
        )
        return
    job_id = parts[1].strip()
    cancelled = False
    raw_id = job_id.replace("broadcast_", "")
    if raw_id.isdigit() and hasattr(db, "cancel_scheduled_broadcast"):
        cancelled = await db.cancel_scheduled_broadcast(int(raw_id))
    if not cancelled and scheduler:
        job = scheduler.get_job(job_id)
        if job:
            scheduler.remove_job(job_id)
            cancelled = True
    if not cancelled:
        await message.reply(f"❌ Задача <code>{escape(job_id)}</code> не найдена. Возможно, она уже выполнилась.", parse_mode="HTML")
        return
    logger.info(f"Admin {message.from_user.id} cancelled broadcast job {job_id}")
    await message.reply(f"✅ Рассылка <code>{escape(job_id)}</code> отменена.", parse_mode="HTML")


# --- TAG RULE COMMANDS ---

def _skip_keyboard():
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    from app.callbacks import GeneralAction
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_skip"], callback_data="tag_rule_skip"))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()))
    return builder.as_markup()

def _cancel_keyboard():
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    from app.callbacks import GeneralAction
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_cancel"], callback_data=GeneralAction(action="cancel_dialog").pack()))
    return builder.as_markup()


@router.message(Command("get_thread_id", ignore_case=True))
async def cmd_get_thread_id(message: Message):
    """Отвечает ID текущего топика."""
    if message.message_thread_id:
        await message.reply(LEXICON_RU["msg_get_thread_id"].format(thread_id=message.message_thread_id), parse_mode="HTML")
    else:
        await message.reply(LEXICON_RU["msg_no_thread_id"])


@router.message(Command("list_tag_rules", ignore_case=True), F.chat.type == "private")
async def cmd_list_tag_rules(target: Message | CallbackQuery, override_del_min: int | None = None):
    """Показывает все правила начисления по хэштегам и настройку автоудаления ответа в группе."""
    rules = await db.get_all_tag_rules()

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    from app.callbacks import SettingsAction

    if override_del_min is not None:
        del_min = override_del_min
    else:
        del_min_raw = await db.get_setting("tag_reward_delete_minutes", "1")
        del_min = int(del_min_raw) if str(del_min_raw).isdigit() else 1
    del_label = f"через {del_min} мин." if del_min > 0 else "Не удалять (0 мин)"

    builder = InlineKeyboardBuilder()
    presets = [(0, "0м (выкл)"), (1, "1м"), (3, "3м"), (5, "5м")]
    preset_btns = []
    for mins, label in presets:
        prefix = "✅ " if del_min == mins else ""
        preset_btns.append(
            InlineKeyboardButton(
                text=f"{prefix}{label}",
                callback_data=SettingsAction(action=f"set_tag_del_{mins}").pack(),
            )
        )
    custom_prefix = "✅ " if del_min not in (0, 1, 3, 5) else ""
    custom_label = f"{custom_prefix}⌨️ {del_min}м" if del_min not in (0, 1, 3, 5) else "⌨️ Своё"
    preset_btns.append(
        InlineKeyboardButton(
            text=custom_label,
            callback_data=SettingsAction(action="prompt_tag_del").pack(),
        )
    )

    if not rules:
        text = (
            LEXICON_RU["msg_tag_rules_list_empty"]
            + f"\n\n⏱ <b>Исчезновение ответа бота в группе:</b> <b>{del_label}</b>"
        )
        builder.row(*preset_btns)
        builder.row(InlineKeyboardButton(text="➕ Добавить правило", callback_data="add_tag_rule_btn"))
        builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_finance").pack()))
        if isinstance(target, Message):
            await target.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        elif isinstance(target, CallbackQuery):
            try:
                await target.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
            except Exception:
                pass
        return

    text = LEXICON_RU["msg_tag_rules_list_header"]
    for rule in rules:
        if rule['limit_amount']:
            if rule['limit_period_days'] == 0:
                limit_str = f", лимит {rule['limit_amount']} (навсегда)"
            elif rule['limit_period_days'] == 1:
                limit_str = f", лимит {rule['limit_amount']}/сутки"
            elif rule['limit_period_days'] == 7:
                limit_str = f", лимит {rule['limit_amount']}/неделю"
            else:
                limit_str = f", лимит {rule['limit_amount']} за {rule['limit_period_days']} дн."
        else:
            limit_str = ""
        thread_str = f", топик {rule['thread_id']}" if rule['thread_id'] else ""
        status = "" if rule['is_active'] else " [откл.]"
        text += LEXICON_RU["msg_tag_rule_row"].format(
            hashtag=rule['hashtag'], min_chars=rule['min_chars'],
            reward=rule['reward'], currency_symbol=CURRENCY_SYMBOL,
            limit_str=limit_str, thread_str=thread_str, rule_id=rule['id']
        ) + status

    text += f"\n\n⏱ <b>Исчезновение ответа бота в группе:</b> <b>{del_label}</b>"

    # Кнопки редактирования и удаления для каждого правила
    for rule in rules:
        builder.row(
            InlineKeyboardButton(text=f"✏️ Изменить #{rule['hashtag']}", callback_data=f"edit_tag_rule_{rule['id']}"),
            InlineKeyboardButton(text=f"🗑 Удалить #{rule['hashtag']}", callback_data=f"del_tag_rule_{rule['id']}"),
        )
    builder.row(*preset_btns)
    builder.row(InlineKeyboardButton(text="➕ Добавить правило", callback_data="add_tag_rule_btn"))
    builder.row(InlineKeyboardButton(text=LEXICON_RU["btn_back"], callback_data=SettingsAction(action="menu_finance").pack()))

    if isinstance(target, Message):
        await target.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
    elif isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        except Exception:
            pass


async def _show_tag_rule_edit_card(target: Message | CallbackQuery, rule_id: int):
    """Отображает карточку точечного редактирования параметров правила #хэштега."""
    rule = await db.get_tag_rule(rule_id)
    if not rule:
        if isinstance(target, CallbackQuery):
            await target.answer(LEXICON_RU["err_tag_rule_not_found"], show_alert=True)
        else:
            await target.answer(LEXICON_RU["err_tag_rule_not_found"])
        return

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton

    limit_amt = rule.get("limit_amount") or 0
    limit_days = rule.get("limit_period_days") or 0
    if limit_amt == 0:
        limit_desc = "Без лимита (0)"
    elif limit_days == 0:
        limit_desc = f"{limit_amt} раз (навсегда)"
    elif limit_days == 1:
        limit_desc = f"{limit_amt} раз / сутки"
    elif limit_days == 7:
        limit_desc = f"{limit_amt} раз / 7 дней"
    else:
        limit_desc = f"{limit_amt} раз за {limit_days} дн."

    thread_desc = f"ID {rule['thread_id']}" if rule.get("thread_id") else "Любой топик"
    group_msg_val = rule.get("group_msg") or "(не отправляется)"
    bot_msg_val = rule.get("bot_msg") or "(стандартное сообщение)"
    reaction_val = rule.get("reaction") or "🏅"
    reward_str = format_amount(rule["reward"])

    text = (
        f"✏️ <b>Редактирование правила #{escape(rule['hashtag'])}</b> (ID: <code>{rule['id']}</code>)\n\n"
        f"📏 <b>Мин. символов:</b> <b>{rule['min_chars']}</b>\n"
        f"💰 <b>Награда:</b> <b>{reward_str} {CURRENCY_SYMBOL}</b>\n"
        f"🔢 <b>Лимит:</b> <b>{limit_desc}</b>\n"
        f"🧵 <b>Топик:</b> <b>{thread_desc}</b>\n"
        f"🏅 <b>Реакция:</b> {escape(reaction_val)}\n\n"
        f"💬 <b>Ответ бота в группе (нажмите, чтобы скопировать):</b>\n"
        f"<code>{_to_copyable_plain_text(group_msg_val)}</code>\n\n"
        f"✉️ <b>Сообщение в ЛС (нажмите, чтобы скопировать):</b>\n"
        f"<code>{_to_copyable_plain_text(bot_msg_val)}</code>\n\n"
        "👇 <b>Выберите параметр, который хотите изменить:</b>"
    )

    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=f"📏 Мин. симв. ({rule['min_chars']})", callback_data=f"edit_tag_field_{rule_id}:min_chars"),
        InlineKeyboardButton(text=f"💰 Награда ({reward_str} {CURRENCY_SYMBOL})", callback_data=f"edit_tag_field_{rule_id}:reward"),
    )
    builder.row(
        InlineKeyboardButton(text="🔢 Лимит срабатываний", callback_data=f"edit_tag_field_{rule_id}:limit_amount"),
        InlineKeyboardButton(text="🗓 Период лимита (дн.)", callback_data=f"edit_tag_field_{rule_id}:limit_period_days"),
    )
    builder.row(
        InlineKeyboardButton(text=f"🧵 Топик ({thread_desc})", callback_data=f"edit_tag_field_{rule_id}:thread_id"),
        InlineKeyboardButton(text=f"🏅 Реакция ({reaction_val})", callback_data=f"edit_tag_field_{rule_id}:reaction"),
    )
    builder.row(
        InlineKeyboardButton(text="💬 Текст в группе", callback_data=f"edit_tag_field_{rule_id}:group_msg"),
        InlineKeyboardButton(text="✉️ Текст в ЛС", callback_data=f"edit_tag_field_{rule_id}:bot_msg"),
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Назад к списку правил", callback_data="back_to_tag_rules")
    )

    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        except Exception:
            await target.message.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")


@router.callback_query(F.data == "back_to_tag_rules")
async def process_back_to_tag_rules(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await cmd_list_tag_rules(callback)
    await callback.answer()


@router.callback_query(F.data.startswith("edit_tag_rule_"))
async def process_edit_tag_rule_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    raw_id = callback.data.replace("edit_tag_rule_", "")
    if not raw_id.isdigit():
        await callback.answer("Некорректный ID правила.", show_alert=True)
        return
    await _show_tag_rule_edit_card(callback, int(raw_id))


@router.callback_query(F.data.startswith("edit_tag_field_"))
async def process_edit_tag_rule_field_prompt(callback: CallbackQuery, state: FSMContext):
    payload = callback.data.replace("edit_tag_field_", "")
    if ":" not in payload:
        await callback.answer("Ошибка параметра.", show_alert=True)
        return
    rule_id_str, field = payload.split(":", 1)
    if not rule_id_str.isdigit():
        await callback.answer("Некорректный ID правила.", show_alert=True)
        return
    rule_id = int(rule_id_str)
    rule = await db.get_tag_rule(rule_id)
    if not rule:
        await callback.answer(LEXICON_RU["err_tag_rule_not_found"], show_alert=True)
        return

    prompts_map = {
        "min_chars": (
            f"📏 <b>Минимальное количество символов для #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущее значение: <code>{rule['min_chars']}</code>\n"
            "Введите новое целое число (например, <code>200</code>, или <code>0</code> — без ограничения):"
        ),
        "reward": (
            f"💰 <b>Сумма награды для #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущее значение: <code>{format_amount(rule['reward'])}</code> {CURRENCY_SYMBOL}\n"
            "Введите новую сумму в орфах (например, <code>1500</code>):"
        ),
        "limit_amount": (
            f"🔢 <b>Лимит срабатываний для #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущее значение: <code>{rule.get('limit_amount') or 0}</code>\n"
            "Введите, сколько раз участник может получить награду (<code>0</code> — без лимита, <code>1</code> — один раз):"
        ),
        "limit_period_days": (
            f"🗓 <b>Период лимита (в днях) для #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущее значение: <code>{rule.get('limit_period_days') or 0}</code>\n"
            "Введите число дней: <code>0</code> — навсегда (разовый бонус), <code>1</code> — в сутки, <code>7</code> — в неделю:"
        ),
        "thread_id": (
            f"🧵 <b>ID топика для #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущее значение: <code>{rule.get('thread_id') or 0}</code>\n"
            "Введите числовой ID топика (или <code>0</code>, чтобы правило работало во всех топиках группы):"
        ),
        "reaction": (
            f"🏅 <b>Эмодзи-реакция на пост с #{escape(rule['hashtag'])}</b>\n\n"
            f"Текущая реакция: {escape(rule.get('reaction') or '🏅')}\n"
            "Отправьте новый эмодзи (например, ❤️, 🔥, 👍, 🏅):"
        ),
        "group_msg": (
            f"💬 <b>Ответ бота в группе на #{escape(rule['hashtag'])}</b>\n\n"
            "<i>Текущий текст (нажмите, чтобы скопировать в 1 клик):</i>\n"
            f"<code>{_to_copyable_plain_text(rule.get('group_msg') or '')}</code>\n\n"
            "Отправьте новый текст ответа в группе (или отправьте <code>-</code>, чтобы бот не писал ответ в группу).\n"
            "Доступные переменные: <code>{mention}</code> <code>{amount}</code> <code>{currency_symbol}</code> <code>{hashtag}</code> <code>{balance}</code>"
        ),
        "bot_msg": (
            f"✉️ <b>Сообщение в ЛС за #{escape(rule['hashtag'])}</b>\n\n"
            "<i>Текущий текст (нажмите, чтобы скопировать в 1 клик):</i>\n"
            f"<code>{_to_copyable_plain_text(rule.get('bot_msg') or '')}</code>\n\n"
            "Отправьте новый текст сообщения в ЛС (или отправьте <code>-</code> для стандартного текста по умолчанию).\n"
            "Доступные переменные: <code>{mention}</code> <code>{amount}</code> <code>{currency_symbol}</code> <code>{hashtag}</code> <code>{balance}</code>"
        ),
    }

    prompt_text = prompts_map.get(field)
    if not prompt_text:
        await callback.answer("Неизвестное поле.", show_alert=True)
        return

    await state.set_state(AdminEditStates.waiting_for_tag_rule_edit_value)
    await state.update_data(edit_tag_rule_id=rule_id, edit_tag_field=field)

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⬅️ Назад к правилу", callback_data=f"edit_tag_rule_{rule_id}"))
    await callback.message.edit_text(prompt_text, reply_markup=kb.as_markup(), parse_mode="HTML")
    await callback.answer()


@router.message(AdminEditStates.waiting_for_tag_rule_edit_value)
async def process_tag_rule_edit_value_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    data = await state.get_data()
    rule_id = data.get("edit_tag_rule_id")
    field = data.get("edit_tag_field")

    if raw.lower() == "cancel" or raw.startswith("/"):
        await state.clear()
        if rule_id:
            await _show_tag_rule_edit_card(message, int(rule_id))
        return

    if not rule_id or not field:
        await state.clear()
        await cmd_list_tag_rules(message)
        return

    update_kwargs = {}
    if field in ("min_chars", "limit_amount", "limit_period_days"):
        if not raw.isdigit() or int(raw) < 0:
            await message.reply("❌ Введите целое число ≥ 0.")
            return
        update_kwargs[field] = int(raw)
        if field == "limit_amount" and int(raw) == 0:
            update_kwargs["limit_period_days"] = 0
    elif field == "reward":
        from app.utils import validate_amount
        try:
            reward_val = validate_amount(raw)
        except ValueError:
            await message.reply("❌ Введите положительное число орфов, например: 500 или 1500.")
            return
        update_kwargs["reward"] = int(reward_val)
    elif field == "thread_id":
        if raw in ("0", "-", "нет", "none", "all"):
            update_kwargs["thread_id"] = None
        elif raw.lstrip("-").isdigit():
            update_kwargs["thread_id"] = int(raw)
        else:
            await message.reply("❌ Введите числовой ID топика или 0 (для любого топика).")
            return
    elif field == "reaction":
        update_kwargs["reaction"] = raw or "🏅"
    elif field in ("group_msg", "bot_msg"):
        if raw in ("-", "0", "нет", "none"):
            update_kwargs[field] = None
        else:
            update_kwargs[field] = _clean_template_html(message.html_text or raw)

    await db.update_tag_rule_fields(int(rule_id), **update_kwargs)
    from app.handlers.tag_reward_handler import invalidate_tag_rules_cache
    await invalidate_tag_rules_cache()
    await state.clear()
    await message.answer("✅ Параметр правила успешно обновлён!")
    await _show_tag_rule_edit_card(message, int(rule_id))


@router.callback_query(F.data == "add_tag_rule_btn")
async def process_add_tag_rule_btn(callback: CallbackQuery, state: FSMContext):
    await callback.message.delete()
    await cmd_add_tag_rule_start(callback.message, state)
    await callback.answer()


@router.callback_query(F.data.startswith("del_tag_rule_"))
async def process_del_tag_rule(callback: CallbackQuery):
    rule_id = int(callback.data.split("_")[-1])
    rule = await db.get_tag_rule(rule_id)
    if not rule:
        await callback.answer(LEXICON_RU["err_tag_rule_not_found"], show_alert=True)
        return

    await db.delete_tag_rule(rule_id)
    from app.handlers.tag_reward_handler import invalidate_tag_rules_cache
    await invalidate_tag_rules_cache()
    logger.info(f"Admin {callback.from_user.id} deleted tag rule {rule_id} (#{rule['hashtag']})")
    await callback.answer(LEXICON_RU["msg_tag_rule_deleted"].format(rule_id=rule_id))

    # Обновляем список
    await cmd_list_tag_rules(callback)


@router.message(Command("add_tag_rule", ignore_case=True), F.chat.type == "private")
async def cmd_add_tag_rule_start(message: Message, state: FSMContext):
    """Запускает FSM создания правила."""
    await state.set_state(TagRuleCreationStates.waiting_for_hashtag)
    # Удаляем обычную клавиатуру, если она застряла (ReplyKeyboardRemove),
    # а инлайн отправляем через edit_text ниже, но так как это старт, мы просто
    # шлем отдельное сообщение с удалением, а затем сам вопрос.
    from aiogram.types import ReplyKeyboardRemove
    temp_msg = await message.answer("Запускаю процесс создания...", reply_markup=ReplyKeyboardRemove())
    await temp_msg.delete()
    await message.answer(LEXICON_RU["msg_add_tag_rule_hashtag"], reply_markup=_cancel_keyboard(), parse_mode="HTML")


@router.message(TagRuleCreationStates.waiting_for_hashtag)
async def tag_rule_get_hashtag(message: Message, state: FSMContext):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    tag = msg_text.lstrip('#').lower()
    if not tag:
        await message.reply("Введите непустой хэштег.")
        return
    await state.update_data(hashtag=tag)
    await state.set_state(TagRuleCreationStates.waiting_for_min_chars)
    await message.answer(LEXICON_RU["msg_add_tag_rule_min_chars"], reply_markup=_cancel_keyboard())


@router.message(TagRuleCreationStates.waiting_for_min_chars)
async def tag_rule_get_min_chars(message: Message, state: FSMContext):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    if not msg_text.isdigit():
        await message.reply("Введите целое число ≥ 0.")
        return
    await state.update_data(min_chars=int(message.text.strip()))
    await state.set_state(TagRuleCreationStates.waiting_for_reward)
    await message.answer(LEXICON_RU["msg_add_tag_rule_reward"], reply_markup=_cancel_keyboard())


@router.message(TagRuleCreationStates.waiting_for_reward)
async def tag_rule_get_reward(message: Message, state: FSMContext):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    from app.utils import validate_amount
    try:
        reward = validate_amount(msg_text)
    except ValueError:
        await message.reply("Введите положительное целое число орфов (без копеек), например: 100")
        return
    await state.update_data(reward=int(reward))
    await state.set_state(TagRuleCreationStates.waiting_for_limit_amount)
    await message.answer(LEXICON_RU["msg_add_tag_rule_limit_amount"], reply_markup=_cancel_keyboard())


@router.message(TagRuleCreationStates.waiting_for_limit_amount)
async def tag_rule_get_limit_amount(message: Message, state: FSMContext):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    if not msg_text.isdigit():
        await message.reply("Введите целое число ≥ 0.")
        return
    limit_amount = int(message.text.strip())
    await state.update_data(limit_amount=limit_amount)

    if limit_amount == 0:
        # Если лимита нет, то и период не важен
        await state.update_data(limit_period_days=0)
        await state.set_state(TagRuleCreationStates.waiting_for_thread_id)
        await message.answer(LEXICON_RU["msg_add_tag_rule_thread_id"], reply_markup=_skip_keyboard(), parse_mode="HTML")
    else:
        await state.set_state(TagRuleCreationStates.waiting_for_limit_period)
        await message.answer(LEXICON_RU["msg_add_tag_rule_limit_period"], reply_markup=_cancel_keyboard())


@router.message(TagRuleCreationStates.waiting_for_limit_period)
async def tag_rule_get_limit_period(message: Message, state: FSMContext):
    msg_text = (message.text or "").strip()
    if msg_text.lower() == "cancel" or msg_text.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    if not msg_text.isdigit():
        await message.reply("Введите целое число (0, 1, 7 и т.д.).")
        return
    await state.update_data(limit_period_days=int(message.text.strip()))
    await state.set_state(TagRuleCreationStates.waiting_for_thread_id)
    await message.answer(LEXICON_RU["msg_add_tag_rule_thread_id"], reply_markup=_skip_keyboard(), parse_mode="HTML")


@router.callback_query(F.data == "tag_rule_skip", TagRuleCreationStates.waiting_for_thread_id)
async def tag_rule_skip_thread_id(callback: CallbackQuery, state: FSMContext):
    await state.update_data(thread_id=None)
    await state.set_state(TagRuleCreationStates.waiting_for_group_msg)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(LEXICON_RU["msg_add_tag_rule_group_msg"], reply_markup=_skip_keyboard(), parse_mode="HTML")
    await callback.answer()


@router.message(TagRuleCreationStates.waiting_for_thread_id)
async def tag_rule_get_thread_id(message: Message, state: FSMContext):
    txt = (message.text or "").strip()
    if txt.lower() == "cancel" or txt.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    if not txt.lstrip('-').isdigit():
        await message.reply("Введите числовой ID топика или нажмите Skip.")
        return
    await state.update_data(thread_id=int(txt))
    await state.set_state(TagRuleCreationStates.waiting_for_group_msg)
    await message.answer(LEXICON_RU["msg_add_tag_rule_group_msg"], reply_markup=_skip_keyboard(), parse_mode="HTML")


@router.callback_query(F.data == "tag_rule_skip", TagRuleCreationStates.waiting_for_group_msg)
async def tag_rule_skip_group_msg(callback: CallbackQuery, state: FSMContext):
    await state.update_data(group_msg=None)
    await state.set_state(TagRuleCreationStates.waiting_for_bot_msg)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(LEXICON_RU["msg_add_tag_rule_bot_msg"], reply_markup=_skip_keyboard(), parse_mode="HTML")
    await callback.answer()


@router.message(TagRuleCreationStates.waiting_for_group_msg)
async def tag_rule_get_group_msg(message: Message, state: FSMContext):
    txt = (message.text or "").strip()
    if txt.lower() == "cancel" or txt.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    await state.update_data(group_msg=txt)
    await state.set_state(TagRuleCreationStates.waiting_for_bot_msg)
    await message.answer(LEXICON_RU["msg_add_tag_rule_bot_msg"], reply_markup=_skip_keyboard(), parse_mode="HTML")


@router.callback_query(F.data == "tag_rule_skip", TagRuleCreationStates.waiting_for_bot_msg)
async def tag_rule_skip_bot_msg(callback: CallbackQuery, state: FSMContext):
    await state.update_data(bot_msg=None)
    await state.set_state(TagRuleCreationStates.waiting_for_reaction)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(LEXICON_RU["msg_add_tag_rule_reaction"], reply_markup=_skip_keyboard())
    await callback.answer()


@router.message(TagRuleCreationStates.waiting_for_bot_msg)
async def tag_rule_get_bot_msg(message: Message, state: FSMContext):
    txt = (message.text or "").strip()
    if txt.lower() == "cancel" or txt.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    await state.update_data(bot_msg=txt)
    await state.set_state(TagRuleCreationStates.waiting_for_reaction)
    await message.answer(LEXICON_RU["msg_add_tag_rule_reaction"], reply_markup=_skip_keyboard())


@router.callback_query(F.data == "tag_rule_skip", TagRuleCreationStates.waiting_for_reaction)
async def tag_rule_skip_reaction(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_reply_markup(reply_markup=None)
    await _finish_tag_rule(callback.message, state, reaction='🏅')
    await callback.answer()


@router.message(TagRuleCreationStates.waiting_for_reaction)
async def tag_rule_get_reaction(message: Message, state: FSMContext):
    txt = (message.text or "").strip()
    if txt.lower() == "cancel" or txt.startswith('/'):
        await state.clear()
        await message.answer(LEXICON_RU["msg_action_cancelled_plain"])
        from app.handlers.user_commands import show_main_menu
        return await show_main_menu(message)
    await _finish_tag_rule(message, state, reaction=txt)


async def _finish_tag_rule(message, state: FSMContext, reaction: str):
    data = await state.get_data()
    await state.clear()
    rule_id = await db.create_tag_rule(
        hashtag=data['hashtag'],
        min_chars=data['min_chars'],
        reward=data['reward'],
        limit_amount=data['limit_amount'],
        limit_period_days=data.get('limit_period_days', 1),
        thread_id=data.get('thread_id'),
        group_msg=data.get('group_msg'),
        bot_msg=data.get('bot_msg'),
        reaction=reaction
    )
    from app.handlers.tag_reward_handler import invalidate_tag_rules_cache
    await invalidate_tag_rules_cache()
    logger.info(f"Tag rule #{rule_id} created: #{data['hashtag']} -> {data['reward']}")
    from app.keyboards import get_back_to_settings_keyboard
    await message.answer(
        LEXICON_RU["msg_tag_rule_created"].format(
            rule_id=rule_id, hashtag=data['hashtag'], reward=data['reward'],
            currency_symbol=CURRENCY_SYMBOL
        ),
        reply_markup=get_back_to_settings_keyboard(),
        parse_mode="HTML"
    )


async def _auto_delete_message(msg, delay_sec: float = 5.0):
    import asyncio
    await asyncio.sleep(delay_sec)
    try:
        await msg.delete()
    except Exception:
        pass


@router.message(Command("set_market_thread"))
async def cmd_set_market_thread(message: Message):
    if message.chat.type not in ["group", "supergroup"]:
        await message.reply("❌ Эту команду нужно вызывать в группе/супергруппе в нужном топике.")
        return

    thread_id = message.message_thread_id
    # 1. Сразу удаляем саму команду из топика, чтобы не засорять чат
    try:
        await message.delete()
    except Exception:
        pass

    if thread_id is None:
        await db.set_setting("market_thread_id", "0")
        topic_status = "Общий чат (General)"
        notice_text = "✅ Привязка сброшена: объявления Игромаркета будут публиковаться в общий чат.\n<i>(Сообщение удалится через 5 сек.)</i>"
    else:
        await db.set_setting("market_thread_id", str(thread_id))
        topic_status = f"ID {thread_id} (привязан ✅)"
        notice_text = f"✅ Топик Игромаркета успешно привязан (ID темы: <code>{thread_id}</code>).\n<i>(Сообщение удалится через 5 сек.)</i>"

    # 2. Показываем исчезающее через 5 секунд уведомление в топике
    try:
        sent_notice = await message.bot.send_message(
            chat_id=message.chat.id,
            message_thread_id=thread_id,
            text=notice_text,
            parse_mode="HTML",
        )
        import asyncio
        asyncio.create_task(_auto_delete_message(sent_notice, 5.0))
    except Exception:
        pass

    # 3. Автоматически обновляем открытое окно «Топики и сводка событий» в ЛС с ботом
    try:
        ref = await db.get_setting("admin_topics_msg_ref", "")
        if ref and ":" in ref:
            ref_chat_id_str, ref_msg_id_str = ref.split(":", 1)
            updated_text, updated_kb = await _build_topics_settings_view(
                extra_note=f"\n\n✅ <b>Обновлено только что (Игромаркет):</b> {topic_status}."
            )
            await message.bot.edit_message_text(
                chat_id=int(ref_chat_id_str),
                message_id=int(ref_msg_id_str),
                text=updated_text,
                reply_markup=updated_kb,
                parse_mode="HTML",
            )
    except Exception as e:
        logger.debug(f"Could not auto-update admin topics message in DM: {e}")


@router.message(Command("set_welcome_thread", ignore_case=True))
async def cmd_set_welcome_thread(message: Message):
    if message.chat.type not in ["group", "supergroup"]:
        await message.reply("❌ Эту команду нужно вызывать в группе/супергруппе внутри топика «Знакомство, нетворкинг».")
        return

    thread_id = message.message_thread_id
    try:
        await message.delete()
    except Exception:
        pass

    if thread_id is None:
        await db.set_setting("welcome_thread_id", "0")
        topic_status = "Общий чат (General)"
        notice_text = "✅ Привязка сброшена: приветствия новых участников будут публиковаться в общий чат.\n<i>(Сообщение удалится через 5 сек.)</i>"
    else:
        await db.set_setting("welcome_thread_id", str(thread_id))
        topic_status = f"ID {thread_id} (привязан ✅)"
        notice_text = (
            f"✅ Топик приветствия («Знакомство») успешно привязан (ID темы: <code>{thread_id}</code>).\n"
            "Теперь приветствия новичков и прямая кнопка перехода ведут прямо сюда.\n"
            "<i>(Сообщение удалится через 5 сек.)</i>"
        )

    try:
        sent_notice = await message.bot.send_message(
            chat_id=message.chat.id,
            message_thread_id=thread_id,
            text=notice_text,
            parse_mode="HTML",
        )
        import asyncio
        asyncio.create_task(_auto_delete_message(sent_notice, 5.0))
    except Exception:
        pass

    try:
        ref = await db.get_setting("admin_topics_msg_ref", "")
        if ref and ":" in ref:
            ref_chat_id_str, ref_msg_id_str = ref.split(":", 1)
            updated_text, updated_kb = await _build_topics_settings_view(
                extra_note=f"\n\n✅ <b>Обновлено только что (Топик Знакомства):</b> {topic_status}."
            )
            await message.bot.edit_message_text(
                chat_id=int(ref_chat_id_str),
                message_id=int(ref_msg_id_str),
                text=updated_text,
                reply_markup=updated_kb,
                parse_mode="HTML",
            )
    except Exception as e:
        logger.debug(f"Could not auto-update admin topics message in DM: {e}")


@router.message(Command("set_digest_thread", "set_events_thread", ignore_case=True))
async def cmd_set_digest_thread(message: Message):
    if message.chat.type not in ["group", "supergroup"]:
        await message.reply("❌ Эту команду нужно вызывать в группе/супергруппе в нужном топике (например, в «Активности»).")
        return

    thread_id = message.message_thread_id
    try:
        await message.delete()
    except Exception:
        pass

    if thread_id is None:
        await db.set_setting("events_digest_thread_id", "0")
        topic_status = "Общий чат (General)"
        notice_text = "✅ Привязка сброшена: еженедельная афиша событий будет публиковаться в общий чат.\n<i>(Сообщение удалится через 5 сек.)</i>"
    else:
        await db.set_setting("events_digest_thread_id", str(thread_id))
        await db.set_setting("events_digest_enabled", "1")
        topic_status = f"ID {thread_id} (привязан ✅)"
        notice_text = (
            f"✅ Топик еженедельной афиши событий привязан (ID темы: <code>{thread_id}</code>) и авто-публикация включена.\n"
            "<i>(Сообщение удалится через 5 сек.)</i>"
        )

    try:
        sent_notice = await message.bot.send_message(
            chat_id=message.chat.id,
            message_thread_id=thread_id,
            text=notice_text,
            parse_mode="HTML",
        )
        import asyncio
        asyncio.create_task(_auto_delete_message(sent_notice, 5.0))
    except Exception:
        pass

    try:
        ref = await db.get_setting("admin_topics_msg_ref", "")
        if ref and ":" in ref:
            ref_chat_id_str, ref_msg_id_str = ref.split(":", 1)
            updated_text, updated_kb = await _build_topics_settings_view(
                extra_note=f"\n\n✅ <b>Обновлено только что (Афиша событий):</b> {topic_status}."
            )
            await message.bot.edit_message_text(
                chat_id=int(ref_chat_id_str),
                message_id=int(ref_msg_id_str),
                text=updated_text,
                reply_markup=updated_kb,
                parse_mode="HTML",
            )
    except Exception as e:
        logger.debug(f"Could not auto-update admin topics message in DM: {e}")


@router.message(Command("post_digest", ignore_case=True), F.chat.type == "private")
async def cmd_post_digest(message: Message):
    """Публикует и закрепляет еженедельную афишу событий в группе немедленно."""
    from app.services.events_digest import publish_weekly_events_digest

    res = await publish_weekly_events_digest(message.bot, force=True)
    if res.get("ok"):
        pin_info = "и закреплено 📌" if res.get("pinned") else "(опубликовано без закрепа — дайте боту право закреплять сообщения)"
        thread_info = f"топик ID {res['thread_id']}" if res.get("thread_id") else "общий чат (General)"
        await message.answer(
            f"✅ Еженедельная афиша ({res['events_count']} событий) отправлена в {thread_info} {pin_info}."
        )
    elif res.get("reason") == "no_events":
        await message.answer("ℹ️ На ближайшие 7 дней нет запланированных событий — афиша не опубликована.")
    elif res.get("reason") == "no_main_group":
        await message.answer("❌ Не задан <code>MAIN_GROUP_ID</code> в конфигурации бота.", parse_mode="HTML")
    else:
        await message.answer(f"❌ Не удалось опубликовать афишу: {res.get('reason')}")


@router.message(Command("status", ignore_case=True), F.chat.type == "private")
async def cmd_status(message: Message, bot: Bot, scheduler: AsyncIOScheduler = None):
    """Выводит состояние всех систем и сервисов бота."""
    from app.handlers.user_commands import ensure_role_bottom_keyboard
    await ensure_role_bottom_keyboard(bot, message.from_user.id, user_is_admin=True)
    wait_msg = await message.answer("⏳ <i>Опрашиваю сервисы (Koyeb, Supabase, Upstash, Telegram)...</i>", parse_mode="HTML")
    try:
        from app.services.dashboard import get_system_status, format_telegram_status, get_dashboard_url
        from app.keyboards import get_status_keyboard

        status_data = await get_system_status(bot=bot, scheduler=scheduler)
        text = format_telegram_status(status_data)
        url = get_dashboard_url()
        keyboard = get_status_keyboard(dashboard_url=url)
        await wait_msg.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        logger.exception(f"Error checking status: {e}")
        await wait_msg.edit_text(f"❌ Ошибка проверки статуса: {escape(str(e))}")


@router.callback_query(GeneralAction.filter(F.action == "refresh_status"))
async def callback_refresh_status(callback: CallbackQuery, bot: Bot, scheduler: AsyncIOScheduler = None):
    """Обновляет статус системы по нажатию инлайн-кнопки."""
    try:
        from app.services.dashboard import get_system_status, format_telegram_status, get_dashboard_url
        from app.keyboards import get_status_keyboard

        status_data = await get_system_status(bot=bot, scheduler=scheduler)
        text = format_telegram_status(status_data)
        url = get_dashboard_url()
        keyboard = get_status_keyboard(dashboard_url=url)

        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
            await callback.answer("✅ Статус обновлен")
        except Exception as edit_err:
            if "message is not modified" in str(edit_err).lower():
                await callback.answer("Данные уже актуальны")
            else:
                raise edit_err
    except Exception as e:
        logger.exception(f"Error refreshing status in callback: {e}")
        await callback.answer("❌ Ошибка при обновлении", show_alert=True)


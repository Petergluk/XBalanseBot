# app/handlers/poll_handlers.py
"""Независимый модуль голосований по методу Majority Judgment («голосование большинством»).

Вся работа (создание, 1-тап голосование, просмотр итогов, закрытие) проходит в ЛС с ботом.
В группу публикуется аккуратная карточка с deep-link кнопкой «🗳 Проголосовать»,
которая ведёт в личку на нужный опрос (1 человек = 1 персональный бюллетень).
"""
import logging
from html import escape
from typing import Dict, List, Optional, Sequence

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.callbacks import GeneralAction, PollAction
from app.config import MAIN_GROUP_ID
from app.database import db
from app.services.schulze import compute_schulze, format_schulze_results_html
from app.services.availability_poll import (
    ALL_SLOTS_MASK,
    COMMON_UTC_OFFSETS,
    SLOT_HOURS,
    compute_availability_heatmap,
    count_selected_slots,
    format_availability_results_html,
    format_local_hour_for_offset,
    format_utc_offset,
    next_scope,
    normalize_scope,
    scope_label,
    slot_label,
    toggle_slot_bit,
    toggle_weekend_both,
)
from app.services.majority_judgment import (
    GRADES_META,
    ORDERED_GRADES,
    compute_majority_judgment,
    format_results_html,
    grade_emoji,
    grade_label,
)
from app.states import PollCreationStates, PollEditStates
from app.utils import ensure_user_exists, is_admin

router = Router()
logger = logging.getLogger(__name__)

MIN_OPTIONS = 2
MAX_OPTIONS = 20
MAX_TITLE_LEN = 180
MAX_DESC_LEN = 500
MAX_OPTION_LEN = 120
POLLS_PAGE_SIZE = 8
RANK_EMOJIS = {
    1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣",
    6: "6️⃣", 7: "7️⃣", 8: "8️⃣", 9: "9️⃣", 10: "🔟",
}


def _poll_type(poll: Dict) -> str:
    raw = poll.get("poll_type")
    if raw in ("schulze", "availability"):
        return raw
    return "mj"


def _poll_type_label(ptype: str) -> str:
    if ptype == "schulze":
        return "Метод Шульца (ранжирование)"
    if ptype == "availability":
        return "Удобное время (тепловая карта)"
    return "Majority Judgment (1–5)"


def _rank_icon(pos: int) -> str:
    return RANK_EMOJIS.get(pos, f"{pos}.")


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

ADMIN_ONLY_MSG = "⛔️ Управление голосованиями доступно только администраторам. Чтобы проголосовать, нажмите кнопку под опросом в группе."


async def _can_manage_poll(user_tg_id: int, poll: Dict) -> bool:
    return await is_admin(user_tg_id)


async def _poll_deep_link(bot: Bot, poll_id: int) -> str:
    me = await bot.get_me()
    return f"https://t.me/{me.username}?start=poll_{int(poll_id)}"


async def _safe_edit_or_send(target: Message | CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup | None = None):
    if isinstance(target, CallbackQuery) and target.message:
        try:
            await target.message.edit_text(
                text,
                reply_markup=reply_markup,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            return target.message
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                return target.message
            logger.debug(f"Could not edit poll message, sending new: {e}")
        return await target.message.answer(
            text,
            reply_markup=reply_markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    msg = target if isinstance(target, Message) else target.message
    return await msg.answer(
        text,
        reply_markup=reply_markup,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def _format_group_card_html(
    poll: Dict,
    options: Sequence[Dict],
    voters_count: int,
    bot_username: str,
) -> str:
    anon_label = "анонимное" if poll.get("is_anonymous", True) else "открытое"
    ptype = _poll_type(poll)
    if ptype == "availability":
        sc_lbl = scope_label(poll.get("avail_scope"))
        lines = ["🕐 <b>Опрос удобного времени</b>", f"<b>{escape(poll['title'])}</b>"]
        if poll.get("description"):
            lines.append(f"<i>{escape(poll['description'])}</i>")
        lines.append("")
        lines.append(f"Дни: <b>{sc_lbl}</b> · {anon_label} · Ответило: <b>{voters_count}</b> чел.")
        lines.append("")
        lines.append("<i>Укажите свой часовой пояс и отметьте 2-часовые окна (06:00–00:00) — бот сам пересчитает всё в московское время и построит тепловую карту.</i>")
        return "\n".join(lines)
    header = "🗳 <b>Голосование (Метод Шульца)</b>" if ptype == "schulze" else "🗳 <b>Голосование (Majority Judgment)</b>"
    hint = (
        "<i>Нажимайте на варианты по очереди — от самого желанного к менее желанному. Побеждает выбор большинства по матрице Шульца.</i>"
        if ptype == "schulze"
        else "<i>Оцените каждый вариант от 1 до 5. Побеждает лучшая медиана.</i>"
    )
    lines = [header, f"<b>{escape(poll['title'])}</b>"]
    if poll.get("description"):
        lines.append(f"<i>{escape(poll['description'])}</i>")
    lines.append("")
    lines.append(f"Вариантов: <b>{len(options)}</b> · {anon_label} · Проголосовало: <b>{voters_count}</b> чел.")
    lines.append("")
    for idx, opt in enumerate(options, start=1):
        lines.append(f"{idx}. {escape(opt['label'])}")
    lines.append("")
    lines.append(hint)
    return "\n".join(lines)


def _group_vote_keyboard(bot_username: str, poll_id: int) -> InlineKeyboardMarkup:
    url = f"https://t.me/{bot_username}?start=poll_{int(poll_id)}"
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🗳 Проголосовать", url=url)]]
    )


async def _refresh_group_card(bot: Bot, poll_id: int) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll or not poll.get("group_chat_id") or not poll.get("group_message_id"):
        return
    if poll.get("status") != "active":
        return
    try:
        options = await db.get_mj_poll_options(poll_id)
        voters_count = await db.get_mj_voters_count(poll_id)
        me = await bot.get_me()
        text = _format_group_card_html(poll, options, voters_count, me.username)
        await bot.edit_message_text(
            chat_id=int(poll["group_chat_id"]),
            message_id=int(poll["group_message_id"]),
            text=text,
            reply_markup=_group_vote_keyboard(me.username, poll_id),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            logger.debug(f"Could not refresh group poll card {poll_id}: {e}")
    except Exception as e:
        logger.debug(f"Unexpected error refreshing group poll card {poll_id}: {e}")


async def _publish_poll_to_group(bot: Bot, poll_id: int) -> Optional[Message]:
    poll = await db.get_mj_poll(poll_id)
    if not poll or not MAIN_GROUP_ID:
        return None
    options = await db.get_mj_poll_options(poll_id)
    voters_count = await db.get_mj_voters_count(poll_id)
    me = await bot.get_me()
    text = _format_group_card_html(poll, options, voters_count, me.username)
    sent = await bot.send_message(
        chat_id=int(MAIN_GROUP_ID),
        text=text,
        reply_markup=_group_vote_keyboard(me.username, poll_id),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await db.update_mj_poll_message(poll_id, sent.chat.id, sent.message_id, None)
    return sent


def _parse_options_text(raw: str) -> List[str]:
    result: List[str] = []
    seen = set()
    for line in (raw or "").splitlines():
        cleaned = line.strip()
        # Убираем типичную нумерацию вроде "1. Вариант" или "- Вариант"
        if len(cleaned) > 2 and cleaned[0] in "-•*" and cleaned[1] == " ":
            cleaned = cleaned[2:].strip()
        elif len(cleaned) > 3 and cleaned[0].isdigit():
            pos = 0
            while pos < len(cleaned) and cleaned[pos].isdigit():
                pos += 1
            if pos < len(cleaned) and cleaned[pos] in ".)" and (pos + 1 < len(cleaned) and cleaned[pos + 1] == " "):
                cleaned = cleaned[pos + 2:].strip()
        if not cleaned:
            continue
        if len(cleaned) > MAX_OPTION_LEN:
            cleaned = cleaned[:MAX_OPTION_LEN].rstrip()
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


# ---------------------------------------------------------------------------
# Экраны
# ---------------------------------------------------------------------------

async def show_polls_menu(target: Message | CallbackQuery, page: int = 0) -> None:
    """Список активных и недавних закрытых голосований."""
    polls = await db.list_mj_polls(limit=40)
    total = len(polls)
    max_page = max(0, (total - 1) // POLLS_PAGE_SIZE) if total else 0
    page = max(0, min(page, max_page))
    chunk = polls[page * POLLS_PAGE_SIZE:(page + 1) * POLLS_PAGE_SIZE]

    lines = [
        "🗳 <b>Голосования сообщества</b>",
        "",
        "Методы: <b>Шульце</b> (ранжирование), <b>Majority Judgment</b> (1–5 по медиане) и <b>Удобное время</b> (тепловая карта по MSK).",
    ]
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="➕ Создать голосование", callback_data=PollAction(action="new").pack())]
    ]

    if not chunk:
        lines.append("")
        lines.append("<i>Пока нет ни одного голосования. Создайте первое!</i>")
    else:
        lines.append("")
        for p in chunk:
            st = "🟢" if p["status"] == "active" else "🏁"
            pt = _poll_type(p)
            kind = "🕐" if pt == "availability" else ("🔢" if pt == "schulze" else "📊")
            title_short = p["title"] if len(p["title"]) <= 34 else p["title"][:31] + "…"
            voters = int(p.get("voters_count") or 0)
            rows.append([
                InlineKeyboardButton(
                    text=f"{st}{kind} {title_short} ({voters})",
                    callback_data=PollAction(action="view", poll_id=int(p["id"])).pack(),
                )
            ])

    if max_page > 0:
        nav: List[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=PollAction(action="list", page=page - 1).pack()))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max_page + 1}", callback_data=PollAction(action="list", page=page).pack()))
        if page < max_page:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=PollAction(action="list", page=page + 1).pack()))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data=GeneralAction(action="main_menu").pack())])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


async def show_poll_card(target: Message | CallbackQuery, poll_id: int) -> None:
    """Карточка конкретного голосования в ЛС."""
    user_tg_id = target.from_user.id
    poll = await db.get_mj_poll(poll_id)
    if not poll:
        btn = (
            InlineKeyboardButton(text="🗳 К списку голосований", callback_data=PollAction(action="list").pack())
            if await is_admin(user_tg_id)
            else InlineKeyboardButton(text="🏠 Главное меню", callback_data=GeneralAction(action="main_menu").pack())
        )
        await _safe_edit_or_send(
            target,
            "❌ Голосование не найдено или было удалено.",
            InlineKeyboardMarkup(inline_keyboard=[[btn]]),
        )
        return

    options = await db.get_mj_poll_options(poll_id)
    ptype = _poll_type(poll)
    user_votes = await db.get_mj_user_votes(poll_id, user_tg_id) if ptype == "mj" else {}
    user_ranking = await db.get_mj_user_ranking(poll_id, user_tg_id) if ptype == "schulze" else []
    user_avail = await db.get_avail_poll_response(poll_id, user_tg_id) if ptype == "availability" else None
    voters_count = await db.get_mj_voters_count(poll_id)
    can_manage = await _can_manage_poll(user_tg_id, poll)
    user_is_admin = await is_admin(user_tg_id)
    is_active = poll["status"] == "active"
    anon_label = "анонимное" if poll.get("is_anonymous", True) else "открытое"
    deep_link = await _poll_deep_link(target.bot, poll_id)

    lines = [
        f"{'🟢' if is_active else '🏁'} <b>{escape(poll['title'])}</b>",
    ]
    if poll.get("description"):
        lines.append(f"<i>{escape(poll['description'])}</i>")
    lines.append("")
    lines.append(
        f"Метод: <b>{_poll_type_label(ptype)}</b>\n"
        f"Статус: <b>{'идёт' if is_active else 'завершено'}</b> · {anon_label} · "
        f"Проголосовало: <b>{voters_count}</b> чел."
    )
    if ptype == "availability":
        sc = normalize_scope(poll.get("avail_scope"))
        lines.append(f"Дни: <b>{scope_label(sc)}</b> · слоты по 2 часа (06:00–00:00 по вашему времени)")
        if user_avail:
            cnt = count_selected_slots(
                user_avail.get("sat_mask", 0),
                user_avail.get("sun_mask", 0),
                user_avail.get("wd_mask", 0),
                scope=sc,
            )
            lines.append("")
            lines.append(
                f"✅ Вы уже отметили время: <b>{cnt}</b> слот(ов) · пояс <b>{format_utc_offset(user_avail['utc_offset_hours'])}</b>"
            )
    elif ptype == "schulze" and user_ranking:
        opt_map = {int(o["id"]): o["label"] for o in options}
        lines.append("")
        lines.append("<b>Ваш порядок предпочтения:</b>")
        for pos, oid in enumerate(user_ranking, start=1):
            lines.append(f"{_rank_icon(pos)} {escape(opt_map.get(oid, '?'))}")
        unranked = [o["label"] for o in options if int(o["id"]) not in set(user_ranking)]
        if unranked:
            lines.append(f"<i>Без места (ниже остальных): {', '.join(escape(x) for x in unranked)}</i>")
    elif ptype == "mj" and user_votes:
        lines.append(f"Ваши оценки: <b>{len(user_votes)}</b> из <b>{len(options)}</b>")
        lines.append("")
        for idx, opt in enumerate(options, start=1):
            g = user_votes.get(int(opt["id"]))
            g_str = f"{grade_emoji(g)} {grade_label(g)} ({g})" if g else "— не оценено"
            lines.append(f"{idx}. {escape(opt['label'])}: <b>{g_str}</b>")
    else:
        lines.append("")
        for idx, opt in enumerate(options, start=1):
            lines.append(f"{idx}. {escape(opt['label'])}")

    if user_is_admin:
        lines.append("")
        lines.append(f"🔗 Ссылка для любого топика/чата:\n<code>{deep_link}</code>")

    rows: List[List[InlineKeyboardButton]] = []
    if is_active:
        if ptype == "availability":
            vote_label = "✏️ Изменить моё время" if user_avail else "🕐 Отметить удобное время"
        elif ptype == "schulze":
            vote_label = "🔄 Переголосовать" if user_ranking else "🗳 Проголосовать"
        else:
            vote_label = "✏️ Изменить мои оценки" if len(user_votes) == len(options) and options else (
                "▶️ Продолжить голосование" if user_votes else "🗳 Проголосовать"
            )
        rows.append([
            InlineKeyboardButton(text=vote_label, callback_data=PollAction(action="vote", poll_id=poll_id).pack())
        ])

    rows.append([
        InlineKeyboardButton(text="📊 Результаты", callback_data=PollAction(action="res", poll_id=poll_id).pack())
    ])

    if can_manage:
        if user_is_admin and is_active and not poll.get("group_message_id"):
            rows.append([
                InlineKeyboardButton(text="✏️ Редактировать", callback_data=PollAction(action="edit", poll_id=poll_id).pack()),
                InlineKeyboardButton(text="📢 Опубликовать", callback_data=PollAction(action="pub", poll_id=poll_id).pack()),
            ])
        if is_active:
            rows.append([
                InlineKeyboardButton(text="🔒 Завершить и подвести итоги", callback_data=PollAction(action="cls_ask", poll_id=poll_id).pack())
            ])
        rows.append([
            InlineKeyboardButton(text="🗑 Удалить опрос", callback_data=PollAction(action="del_ask", poll_id=poll_id).pack())
        ])

    if user_is_admin:
        rows.append([
            InlineKeyboardButton(text="⬅️ К списку опросов", callback_data=PollAction(action="list").pack())
        ])
    else:
        rows.append([
            InlineKeyboardButton(text="🏠 Главное меню", callback_data=GeneralAction(action="main_menu").pack())
        ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


async def _show_vote_step(target: Message | CallbackQuery, poll_id: int, opt_idx: int) -> None:
    user_tg_id = target.from_user.id
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active":
        await show_poll_card(target, poll_id)
        return

    options = await db.get_mj_poll_options(poll_id)
    if not options:
        await show_poll_card(target, poll_id)
        return

    opt_idx = max(0, min(opt_idx, len(options) - 1))
    opt = options[opt_idx]
    opt_id = int(opt["id"])
    user_votes = await db.get_mj_user_votes(poll_id, user_tg_id)
    current_grade = user_votes.get(opt_id)

    lines = [
        f"<i>{escape(poll['title'])} · {opt_idx + 1} из {len(options)}</i>",
        "",
        f"<b>{escape(opt['label'])}</b>",
        "",
        (
            f"Текущая оценка: {grade_emoji(current_grade)} {current_grade}"
            if current_grade
            else "Поставьте оценку от 1 до 5:"
        ),
    ]

    grade_row: List[InlineKeyboardButton] = []
    for g in (1, 2, 3, 4, 5):
        emoji, _ = GRADES_META[g]
        btn_text = f"✅{g}" if current_grade == g else f"{emoji}{g}"
        grade_row.append(
            InlineKeyboardButton(
                text=btn_text,
                callback_data=PollAction(action="grade", poll_id=poll_id, option_id=opt_id, grade=g, page=opt_idx).pack(),
            )
        )
    rows: List[List[InlineKeyboardButton]] = [grade_row]

    nav_row: List[InlineKeyboardButton] = []
    if opt_idx > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=PollAction(action="opt", poll_id=poll_id, page=opt_idx - 1).pack()))
    if opt_idx < len(options) - 1:
        nav_row.append(InlineKeyboardButton(text="Далее ➡️", callback_data=PollAction(action="opt", poll_id=poll_id, page=opt_idx + 1).pack()))
    if nav_row:
        rows.append(nav_row)

    rows.append([
        InlineKeyboardButton(text="📋 К карточке", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
        InlineKeyboardButton(text="📊 Итоги", callback_data=PollAction(action="res", poll_id=poll_id).pack()),
    ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


async def _build_results_html(poll: Dict) -> tuple[str, int]:
    poll_id = int(poll["id"])
    ptype = _poll_type(poll)
    if ptype == "availability":
        responses = await db.get_avail_poll_responses(poll_id)
        sc = normalize_scope(poll.get("avail_scope"))
        heatmap = compute_availability_heatmap(responses, scope=sc)
        html_out = format_availability_results_html(
            title=poll["title"],
            heatmap=heatmap,
            is_closed=(poll["status"] == "closed"),
            is_anonymous=bool(poll.get("is_anonymous", True)),
            description=poll.get("description"),
        )
        return html_out, heatmap["total_voters"]
    options = await db.get_mj_poll_options(poll_id)
    if ptype == "schulze":
        ballots = await db.get_mj_schulze_ballots(poll_id)
        outcome = compute_schulze(options, ballots)
        html_out = format_schulze_results_html(
            title=poll["title"],
            outcome=outcome,
            is_closed=(poll["status"] == "closed"),
            is_anonymous=bool(poll.get("is_anonymous", True)),
            description=poll.get("description"),
        )
        return html_out, outcome.total_voters
    grouped = await db.get_mj_votes_grouped(poll_id)
    results = compute_majority_judgment(options, grouped["votes_by_option"])
    html_out = format_results_html(
        title=poll["title"],
        results=results,
        total_voters=grouped["total_voters"],
        is_closed=(poll["status"] == "closed"),
        is_anonymous=bool(poll.get("is_anonymous", True)),
        description=poll.get("description"),
    )
    return html_out, grouped["total_voters"]


async def _show_results(target: Message | CallbackQuery, poll_id: int) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll:
        await show_polls_menu(target)
        return
    text, total_voters = await _build_results_html(poll)
    grouped = {"total_voters": total_voters}

    can_manage = await _can_manage_poll(target.from_user.id, poll)
    rows: List[List[InlineKeyboardButton]] = []
    if poll["status"] == "active":
        rows.append([
            InlineKeyboardButton(text="🔄 Обновить", callback_data=PollAction(action="res", poll_id=poll_id).pack()),
            InlineKeyboardButton(text="🗳 Голосовать", callback_data=PollAction(action="vote", poll_id=poll_id).pack()),
        ])
    if can_manage and not poll.get("is_anonymous", True) and grouped["total_voters"] > 0:
        rows.append([
            InlineKeyboardButton(text="👥 Кто как проголосовал", callback_data=PollAction(action="voters", poll_id=poll_id).pack())
        ])
    if await is_admin(target.from_user.id):
        rows.append([
            InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
            InlineKeyboardButton(text="🗳 Все опросы", callback_data=PollAction(action="list").pack()),
        ])
    else:
        rows.append([
            InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
            InlineKeyboardButton(text="🏠 В меню", callback_data=GeneralAction(action="main_menu").pack()),
        ])
    await _safe_edit_or_send(target, text, InlineKeyboardMarkup(inline_keyboard=rows))


# ---------------------------------------------------------------------------
# Команды и обработчики колбэков
# ---------------------------------------------------------------------------

@router.message(Command("polls", "poll", "vote", ignore_case=True), F.chat.type == "private")
async def cmd_polls(message: Message, state: FSMContext):
    await state.clear()
    await ensure_user_exists(message.from_user.id, message.from_user.username, message.from_user.is_bot)
    if not await is_admin(message.from_user.id):
        await message.answer(ADMIN_ONLY_MSG)
        return
    await show_polls_menu(message, page=0)


@router.callback_query(GeneralAction.filter(F.action == "menu_polls"))
async def cb_menu_polls(callback: CallbackQuery, state: FSMContext):
    await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await show_polls_menu(callback, page=0)


@router.callback_query(PollAction.filter(F.action == "list"))
async def cb_poll_list(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await show_polls_menu(callback, page=callback_data.page)


@router.callback_query(PollAction.filter(F.action == "view"))
async def cb_poll_view(callback: CallbackQuery, callback_data: PollAction):
    await callback.answer()
    await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    await show_poll_card(callback, callback_data.poll_id)


async def _get_schulze_draft(state: FSMContext, poll_id: int) -> Optional[List[int]]:
    data = await state.get_data()
    drafts = data.get("schulze_drafts") or {}
    raw = drafts.get(str(poll_id))
    return [int(x) for x in raw] if isinstance(raw, list) else None


async def _set_schulze_draft(state: FSMContext, poll_id: int, order: List[int]) -> None:
    data = await state.get_data()
    drafts = dict(data.get("schulze_drafts") or {})
    drafts[str(poll_id)] = [int(x) for x in order]
    await state.update_data(schulze_drafts=drafts)


async def _clear_schulze_draft(state: FSMContext, poll_id: int) -> None:
    data = await state.get_data()
    drafts = dict(data.get("schulze_drafts") or {})
    drafts.pop(str(poll_id), None)
    await state.update_data(schulze_drafts=drafts)


async def _show_schulze_vote_screen(target: Message | CallbackQuery, poll_id: int, order: List[int]) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active" or _poll_type(poll) != "schulze":
        await show_poll_card(target, poll_id)
        return
    options = await db.get_mj_poll_options(poll_id)
    valid_ids = {int(o["id"]) for o in options}
    clean_order = [oid for oid in order if oid in valid_ids]
    rank_by_opt = {oid: pos for pos, oid in enumerate(clean_order, start=1)}

    lines = [
        f"🔢 <b>{escape(poll['title'])}</b>",
    ]
    if poll.get("description"):
        lines.append(f"<i>{escape(poll['description'])}</i>")
    lines.extend([
        "",
        "Нажимайте на варианты <b>по порядку предпочтения</b> (1-й клик — лучший, 2-й — следующий и т.д.).",
        "Повторный клик снимает номер. Можно выбрать все или только главные, затем нажмите <b>«Отправить»</b>.",
    ])
    if clean_order:
        lines.append(f"\nВыбрано: <b>{len(clean_order)}</b> из <b>{len(options)}</b>")

    rows: List[List[InlineKeyboardButton]] = []
    for opt in options:
        oid = int(opt["id"])
        r = rank_by_opt.get(oid)
        btn_text = f"{_rank_icon(r)} {opt['label']}" if r else f"⬜ {opt['label']}"
        rows.append([
            InlineKeyboardButton(
                text=btn_text,
                callback_data=PollAction(action="r_tog", poll_id=poll_id, option_id=oid).pack(),
            )
        ])

    action_row: List[InlineKeyboardButton] = []
    if clean_order:
        action_row.append(
            InlineKeyboardButton(text="🔄 Сбросить", callback_data=PollAction(action="r_clr", poll_id=poll_id).pack())
        )
        action_row.append(
            InlineKeyboardButton(
                text=f"✅ Отправить ({len(clean_order)})",
                callback_data=PollAction(action="r_sub", poll_id=poll_id).pack(),
            )
        )
    if action_row:
        rows.append(action_row)

    rows.append([
        InlineKeyboardButton(text="📋 К карточке", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
        InlineKeyboardButton(text="📊 Итоги", callback_data=PollAction(action="res", poll_id=poll_id).pack()),
    ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


def _default_avail_tab(scope: str) -> int:
    return 1 if normalize_scope(scope) == "weekday" else 0


async def _get_avail_draft(state: FSMContext, poll_id: int) -> Optional[Dict[str, int]]:
    data = await state.get_data()
    drafts = data.get("avail_drafts") or {}
    raw = drafts.get(str(poll_id))
    return dict(raw) if isinstance(raw, dict) else None


async def _set_avail_draft(state: FSMContext, poll_id: int, draft: Dict[str, int]) -> None:
    data = await state.get_data()
    drafts = dict(data.get("avail_drafts") or {})
    drafts[str(poll_id)] = {
        "tz": int(draft.get("tz", 3)),
        "sat": int(draft.get("sat", 0)) & ALL_SLOTS_MASK,
        "sun": int(draft.get("sun", 0)) & ALL_SLOTS_MASK,
        "wd": int(draft.get("wd", 0)) & ALL_SLOTS_MASK,
        "tab": 1 if int(draft.get("tab", 0)) == 1 else 0,
    }
    await state.update_data(avail_drafts=drafts)


async def _clear_avail_draft(state: FSMContext, poll_id: int) -> None:
    data = await state.get_data()
    drafts = dict(data.get("avail_drafts") or {})
    if str(poll_id) in drafts:
        drafts.pop(str(poll_id), None)
        await state.update_data(avail_drafts=drafts)


async def _show_avail_tz_picker(target: Message | CallbackQuery, poll_id: int, current_tz: Optional[int] = None) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll:
        await show_poll_card(target, poll_id)
        return
    lines = [
        f"🕐 <b>Сколько у вас сейчас времени?</b>",
        f"<i>{escape(poll['title'])}</i>",
        "",
        "Выберите кнопку с вашим текущим часом — бот сам пересчитает все слоты к московскому времени (МСК) и запомнит выбор для будущих опросов:",
    ]
    rows: List[List[InlineKeyboardButton]] = []
    pair: List[InlineKeyboardButton] = []
    for idx, (offset, label) in enumerate(COMMON_UTC_OFFSETS):
        hhmm = format_local_hour_for_offset(offset)
        mark = "✅ " if current_tz is not None and int(current_tz) == offset else ""
        pair.append(
            InlineKeyboardButton(
                text=f"{mark}{hhmm} ({label})",
                callback_data=PollAction(action="av_st", poll_id=poll_id, page=idx).pack(),
            )
        )
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([
        InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack())
    ])
    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


async def _show_avail_grid(target: Message | CallbackQuery, poll_id: int, draft: Dict[str, int]) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active" or _poll_type(poll) != "availability":
        await show_poll_card(target, poll_id)
        return

    sc = normalize_scope(poll.get("avail_scope"))
    tab = int(draft.get("tab", _default_avail_tab(sc)))
    if sc == "weekend":
        tab = 0
    elif sc == "weekday":
        tab = 1

    tz_off = int(draft.get("tz", 3))
    sat_mask = int(draft.get("sat", 0)) & ALL_SLOTS_MASK
    sun_mask = int(draft.get("sun", 0)) & ALL_SLOTS_MASK
    wd_mask = int(draft.get("wd", 0)) & ALL_SLOTS_MASK
    total_selected = count_selected_slots(sat_mask, sun_mask, wd_mask, scope=sc)

    lines = [
        f"🕐 <b>{escape(poll['title'])}</b>",
        f"Ваш пояс: <b>{format_utc_offset(tz_off)}</b> · сейчас <b>{format_local_hour_for_offset(tz_off)}</b>",
        f"Дни: <b>{scope_label(sc)}</b> · выбрано слотов: <b>{total_selected}</b>",
        "",
    ]
    if tab == 0:
        lines.append(
            "Нажмите на время, чтобы отметить <b>Сб и Вс сразу</b>, "
            "или нажмите <b>Сб</b> / <b>Вс</b> по отдельности:"
        )
    else:
        lines.append("Отметьте все 2-часовые окна по <b>вашему времени</b>, которые удобны в будни (Пн–Пт):")

    rows: List[List[InlineKeyboardButton]] = []
    if sc == "both":
        rows.append([
            InlineKeyboardButton(
                text="• Выходные (Сб/Вс)" if tab == 0 else "Выходные (Сб/Вс)",
                callback_data=PollAction(action="av_tab", poll_id=poll_id, page=0).pack(),
            ),
            InlineKeyboardButton(
                text="• Будни (Пн–Пт)" if tab == 1 else "Будни (Пн–Пт)",
                callback_data=PollAction(action="av_tab", poll_id=poll_id, page=1).pack(),
            ),
        ])

    for idx in range(len(SLOT_HOURS)):
        bit = 1 << idx
        lbl = slot_label(idx)
        if tab == 0:
            sat_on = bool(sat_mask & bit)
            sun_on = bool(sun_mask & bit)
            if sat_on and sun_on:
                both_icon = "✅"
            elif sat_on or sun_on:
                both_icon = "◐"
            else:
                both_icon = "⬜"
            rows.append([
                InlineKeyboardButton(
                    text=f"{both_icon} {lbl}",
                    callback_data=PollAction(action="av_tg", poll_id=poll_id, option_id=idx, grade=0, page=tab).pack(),
                ),
                InlineKeyboardButton(
                    text=f"{'✅' if sat_on else '⬜'} Сб",
                    callback_data=PollAction(action="av_tg", poll_id=poll_id, option_id=idx, grade=1, page=tab).pack(),
                ),
                InlineKeyboardButton(
                    text=f"{'✅' if sun_on else '⬜'} Вс",
                    callback_data=PollAction(action="av_tg", poll_id=poll_id, option_id=idx, grade=2, page=tab).pack(),
                ),
            ])
        else:
            wd_on = bool(wd_mask & bit)
            rows.append([
                InlineKeyboardButton(
                    text=f"{'✅' if wd_on else '⬜'} {lbl} (Пн–Пт)",
                    callback_data=PollAction(action="av_tg", poll_id=poll_id, option_id=idx, grade=3, page=tab).pack(),
                ),
            ])

    rows.append([
        InlineKeyboardButton(
            text=f"🕐 Пояс ({format_local_hour_for_offset(tz_off)})",
            callback_data=PollAction(action="av_tz", poll_id=poll_id).pack(),
        ),
        InlineKeyboardButton(
            text="✨ Всё",
            callback_data=PollAction(action="av_all", poll_id=poll_id, page=tab).pack(),
        ),
        InlineKeyboardButton(
            text="🧹 Сброс",
            callback_data=PollAction(action="av_clr", poll_id=poll_id, page=tab).pack(),
        ),
    ])
    rows.append([
        InlineKeyboardButton(
            text=f"✅ Сохранить ({total_selected})",
            callback_data=PollAction(action="av_sub", poll_id=poll_id).pack(),
        )
    ])
    rows.append([
        InlineKeyboardButton(text="📊 Тепловая карта", callback_data=PollAction(action="res", poll_id=poll_id).pack()),
        InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
    ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


async def _start_availability_vote(callback: CallbackQuery, poll: Dict, state: FSMContext) -> None:
    poll_id = int(poll["id"])
    user_id = callback.from_user.id
    sc = normalize_scope(poll.get("avail_scope"))
    existing = await db.get_avail_poll_response(poll_id, user_id)
    saved_tz = await db.get_user_availability_tz(user_id)
    tz_off = int(existing["utc_offset_hours"]) if existing else (int(saved_tz) if saved_tz is not None else None)
    if tz_off is None:
        draft = {
            "tz": 3,
            "sat": int(existing.get("sat_mask", 0)) if existing else 0,
            "sun": int(existing.get("sun_mask", 0)) if existing else 0,
            "wd": int(existing.get("wd_mask", 0)) if existing else 0,
            "tab": _default_avail_tab(sc),
        }
        await _set_avail_draft(state, poll_id, draft)
        await _show_avail_tz_picker(callback, poll_id, current_tz=None)
        return

    draft = {
        "tz": tz_off,
        "sat": int(existing.get("sat_mask", 0)) if existing else 0,
        "sun": int(existing.get("sun_mask", 0)) if existing else 0,
        "wd": int(existing.get("wd_mask", 0)) if existing else 0,
        "tab": _default_avail_tab(sc),
    }
    await _set_avail_draft(state, poll_id, draft)
    await _show_avail_grid(callback, poll_id, draft)


async def _load_or_init_avail_draft(state: FSMContext, poll: Dict, user_id: int) -> Dict[str, int]:
    poll_id = int(poll["id"])
    draft = await _get_avail_draft(state, poll_id)
    if draft is not None:
        return draft
    sc = normalize_scope(poll.get("avail_scope"))
    existing = await db.get_avail_poll_response(poll_id, user_id)
    saved_tz = await db.get_user_availability_tz(user_id)
    tz_off = int(existing["utc_offset_hours"]) if existing else (int(saved_tz) if saved_tz is not None else 3)
    draft = {
        "tz": tz_off,
        "sat": int(existing.get("sat_mask", 0)) if existing else 0,
        "sun": int(existing.get("sun_mask", 0)) if existing else 0,
        "wd": int(existing.get("wd_mask", 0)) if existing else 0,
        "tab": _default_avail_tab(sc),
    }
    await _set_avail_draft(state, poll_id, draft)
    return draft


@router.callback_query(PollAction.filter(F.action == "av_tz"))
async def cb_avail_pick_tz(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    await callback.answer()
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await show_poll_card(callback, callback_data.poll_id)
        return
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    await _show_avail_tz_picker(callback, callback_data.poll_id, current_tz=draft.get("tz"))


@router.callback_query(PollAction.filter(F.action == "av_st"))
async def cb_avail_set_tz(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    idx = int(callback_data.page)
    if not (0 <= idx < len(COMMON_UTC_OFFSETS)):
        await callback.answer("Некорректный часовой пояс", show_alert=True)
        return
    offset_hours, _label = COMMON_UTC_OFFSETS[idx]
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await callback.answer()
        await show_poll_card(callback, callback_data.poll_id)
        return
    await db.save_user_availability_tz(callback.from_user.id, offset_hours)
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    draft["tz"] = offset_hours
    await _set_avail_draft(state, callback_data.poll_id, draft)
    await callback.answer(f"Пояс: {format_utc_offset(offset_hours)}")
    await _show_avail_grid(callback, callback_data.poll_id, draft)


@router.callback_query(PollAction.filter(F.action == "av_tab"))
async def cb_avail_switch_tab(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    await callback.answer()
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await show_poll_card(callback, callback_data.poll_id)
        return
    sc = normalize_scope(poll.get("avail_scope"))
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    if sc == "both":
        draft["tab"] = 1 if callback_data.page == 1 else 0
    else:
        draft["tab"] = _default_avail_tab(sc)
    await _set_avail_draft(state, callback_data.poll_id, draft)
    await _show_avail_grid(callback, callback_data.poll_id, draft)


@router.callback_query(PollAction.filter(F.action == "av_tg"))
async def cb_avail_toggle_slot(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    slot_idx = int(callback_data.option_id)
    target = int(callback_data.grade)
    if not (0 <= slot_idx < len(SLOT_HOURS)):
        await callback.answer()
        return
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await callback.answer()
        await show_poll_card(callback, callback_data.poll_id)
        return
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    if target == 0:
        draft["sat"], draft["sun"] = toggle_weekend_both(draft["sat"], draft["sun"], slot_idx)
    elif target == 1:
        draft["sat"] = toggle_slot_bit(draft["sat"], slot_idx)
    elif target == 2:
        draft["sun"] = toggle_slot_bit(draft["sun"], slot_idx)
    elif target == 3:
        draft["wd"] = toggle_slot_bit(draft["wd"], slot_idx)
    sc = normalize_scope(poll.get("avail_scope"))
    draft["tab"] = (1 if callback_data.page == 1 else 0) if sc == "both" else _default_avail_tab(sc)
    await _set_avail_draft(state, callback_data.poll_id, draft)
    await callback.answer()
    await _show_avail_grid(callback, callback_data.poll_id, draft)


@router.callback_query(PollAction.filter(F.action == "av_all"))
async def cb_avail_toggle_all(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await callback.answer()
        await show_poll_card(callback, callback_data.poll_id)
        return
    sc = normalize_scope(poll.get("avail_scope"))
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    tab = (1 if callback_data.page == 1 else 0) if sc == "both" else _default_avail_tab(sc)
    draft["tab"] = tab
    if tab == 0:
        all_on = (draft["sat"] & ALL_SLOTS_MASK) == ALL_SLOTS_MASK and (draft["sun"] & ALL_SLOTS_MASK) == ALL_SLOTS_MASK
        draft["sat"] = 0 if all_on else ALL_SLOTS_MASK
        draft["sun"] = 0 if all_on else ALL_SLOTS_MASK
    else:
        all_on = (draft["wd"] & ALL_SLOTS_MASK) == ALL_SLOTS_MASK
        draft["wd"] = 0 if all_on else ALL_SLOTS_MASK
    await _set_avail_draft(state, callback_data.poll_id, draft)
    await callback.answer("Снято" if all_on else "Отмечены все слоты")
    await _show_avail_grid(callback, callback_data.poll_id, draft)


@router.callback_query(PollAction.filter(F.action == "av_clr"))
async def cb_avail_clear_tab(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active":
        await callback.answer()
        await show_poll_card(callback, callback_data.poll_id)
        return
    sc = normalize_scope(poll.get("avail_scope"))
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    tab = (1 if callback_data.page == 1 else 0) if sc == "both" else _default_avail_tab(sc)
    draft["tab"] = tab
    if tab == 0:
        draft["sat"] = 0
        draft["sun"] = 0
    else:
        draft["wd"] = 0
    await _set_avail_draft(state, callback_data.poll_id, draft)
    await callback.answer("Вкладка очищена")
    await _show_avail_grid(callback, callback_data.poll_id, draft)


@router.callback_query(PollAction.filter(F.action == "av_sub"))
async def cb_avail_submit(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active" or _poll_type(poll) != "availability":
        await callback.answer("Опрос уже закрыт или недоступен.", show_alert=True)
        await show_poll_card(callback, poll_id)
        return
    sc = normalize_scope(poll.get("avail_scope"))
    draft = await _load_or_init_avail_draft(state, poll, callback.from_user.id)
    total = count_selected_slots(draft["sat"], draft["sun"], draft["wd"], scope=sc)
    if total == 0:
        await callback.answer("Отметьте хотя бы один удобный слот времени.", show_alert=True)
        return
    await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    await db.save_user_availability_tz(callback.from_user.id, draft["tz"])
    saved = await db.save_avail_poll_response(
        poll_id=poll_id,
        voter_telegram_id=callback.from_user.id,
        utc_offset_hours=draft["tz"],
        sat_mask=draft["sat"] if sc in ("weekend", "both") else 0,
        sun_mask=draft["sun"] if sc in ("weekend", "both") else 0,
        wd_mask=draft["wd"] if sc in ("weekday", "both") else 0,
    )
    if not saved:
        await callback.answer("Не удалось сохранить — возможно, опрос закрыт.", show_alert=True)
        await show_poll_card(callback, poll_id)
        return
    await _clear_avail_draft(state, poll_id)
    await _refresh_group_card(callback.bot, poll_id)
    await callback.answer("✅ Время сохранено!")
    await _show_results(callback, poll_id)


@router.callback_query(PollAction.filter(F.action == "vote"))
async def cb_poll_vote_start(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    await callback.answer()
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active":
        await show_poll_card(callback, poll_id)
        return
    ptype = _poll_type(poll)
    if ptype == "availability":
        await _start_availability_vote(callback, poll, state)
        return
    if ptype == "schulze":
        # Начинаем чистый выбор при «Переголосовать» (если уже был голос) — чтобы удобно заново прокликать
        existing = await db.get_mj_user_ranking(poll_id, callback.from_user.id)
        order = [] if existing else (await _get_schulze_draft(state, poll_id) or [])
        await _set_schulze_draft(state, poll_id, order)
        await _show_schulze_vote_screen(callback, poll_id, order)
        return
    options = await db.get_mj_poll_options(poll_id)
    user_votes = await db.get_mj_user_votes(poll_id, callback.from_user.id)
    start_idx = 0
    for i, opt in enumerate(options):
        if int(opt["id"]) not in user_votes:
            start_idx = i
            break
    await _show_vote_step(callback, poll_id, start_idx)


@router.callback_query(PollAction.filter(F.action == "r_tog"))
async def cb_schulze_toggle(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll_id = callback_data.poll_id
    opt_id = callback_data.option_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active" or _poll_type(poll) != "schulze":
        await callback.answer("Опрос недоступен.", show_alert=True)
        await show_poll_card(callback, poll_id)
        return

    order = await _get_schulze_draft(state, poll_id) or []
    if opt_id in order:
        order.remove(opt_id)
        await callback.answer("Снято с выбора")
    else:
        order.append(opt_id)
        await callback.answer(f"{_rank_icon(len(order))} выбрано")

    await _set_schulze_draft(state, poll_id, order)
    await _show_schulze_vote_screen(callback, poll_id, order)


@router.callback_query(PollAction.filter(F.action == "r_clr"))
async def cb_schulze_clear(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll_id = callback_data.poll_id
    await _set_schulze_draft(state, poll_id, [])
    await callback.answer("Порядок сброшен")
    await _show_schulze_vote_screen(callback, poll_id, [])


@router.callback_query(PollAction.filter(F.action == "r_sub"))
async def cb_schulze_submit(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    poll_id = callback_data.poll_id
    order = await _get_schulze_draft(state, poll_id) or []
    if not order:
        await callback.answer("Выберите хотя бы один вариант.", show_alert=True)
        return

    saved = await db.save_mj_ranking(poll_id, callback.from_user.id, order)
    if not saved:
        await callback.answer("Опрос уже завершён или удалён.", show_alert=True)
        await _clear_schulze_draft(state, poll_id)
        await show_poll_card(callback, poll_id)
        return

    await _clear_schulze_draft(state, poll_id)
    await _refresh_group_card(callback.bot, poll_id)
    await callback.answer("✅ Ваш голос учтён!")

    poll = await db.get_mj_poll(poll_id)
    options = await db.get_mj_poll_options(poll_id)
    opt_map = {int(o["id"]): o["label"] for o in options}
    lines = [
        "✅ <b>Ваш голос учтён!</b>",
        f"<b>{escape(poll['title'])}</b>",
        "",
    ]
    for pos, oid in enumerate(order, start=1):
        lines.append(f"{_rank_icon(pos)} {escape(opt_map.get(oid, '?'))}")
    lines.append("")
    lines.append("<i>Можно переголосовать, пока опрос открыт.</i>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Посмотреть итоги", callback_data=PollAction(action="res", poll_id=poll_id).pack())],
            [
                InlineKeyboardButton(text="🔄 Переголосовать", callback_data=PollAction(action="vote", poll_id=poll_id).pack()),
                InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
            ],
        ]
    )
    await _safe_edit_or_send(callback, "\n".join(lines), kb)


@router.callback_query(PollAction.filter(F.action == "opt"))
async def cb_poll_vote_opt(callback: CallbackQuery, callback_data: PollAction):
    await callback.answer()
    await _show_vote_step(callback, callback_data.poll_id, callback_data.page)


@router.callback_query(PollAction.filter(F.action == "grade"))
async def cb_poll_grade(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    option_id = callback_data.option_id
    grade = callback_data.grade
    if not (1 <= grade <= 5):
        await callback.answer("Некорректная оценка", show_alert=True)
        return

    saved = await db.upsert_mj_vote(poll_id, option_id, callback.from_user.id, grade)
    if not saved:
        await callback.answer("Опрос уже завершён или удалён.", show_alert=True)
        await show_poll_card(callback, poll_id)
        return

    options = await db.get_mj_poll_options(poll_id)
    user_votes = await db.get_mj_user_votes(poll_id, callback.from_user.id)
    await _refresh_group_card(callback.bot, poll_id)

    # Переходим к следующему неоценённому пункту; если всё оценено — показываем сводку
    next_ungraded: Optional[int] = None
    cur_idx = max(0, callback_data.page)
    for offset in range(1, len(options) + 1):
        cand = (cur_idx + offset) % len(options)
        if int(options[cand]["id"]) not in user_votes:
            next_ungraded = cand
            break

    if next_ungraded is not None:
        await callback.answer(f"{grade_emoji(grade)} Сохранено: {grade_label(grade)}")
        await _show_vote_step(callback, poll_id, next_ungraded)
        return

    await callback.answer("✅ Все варианты оценены! Ваш голос учтён.")
    poll = await db.get_mj_poll(poll_id)
    lines = [
        "✅ <b>Ваш голос учтён!</b>",
        f"<b>{escape(poll['title'])}</b>",
        "",
    ]
    for idx, opt in enumerate(options, start=1):
        g = user_votes.get(int(opt["id"]))
        g_str = f"{grade_emoji(g)} {grade_label(g)} ({g})" if g else "—"
        lines.append(f"{idx}. {escape(opt['label'])}: <b>{g_str}</b>")
    lines.append("")
    lines.append("<i>Можете изменить любую оценку, пока голосование открыто.</i>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Посмотреть итоги", callback_data=PollAction(action="res", poll_id=poll_id).pack())],
            [
                InlineKeyboardButton(text="✏️ Изменить оценки", callback_data=PollAction(action="opt", poll_id=poll_id, page=0).pack()),
                InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack()),
            ],
        ]
    )
    await _safe_edit_or_send(callback, "\n".join(lines), kb)


@router.callback_query(PollAction.filter(F.action == "res"))
async def cb_poll_results(callback: CallbackQuery, callback_data: PollAction):
    await callback.answer()
    await _show_results(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "voters"))
async def cb_poll_voters(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll:
        await callback.answer("Опрос не найден", show_alert=True)
        return
    if poll.get("is_anonymous", True) or not await _can_manage_poll(callback.from_user.id, poll):
        await callback.answer("Недоступно для анонимного опроса.", show_alert=True)
        return

    await callback.answer()
    options = await db.get_mj_poll_options(poll_id)
    opt_labels = {int(o["id"]): o["label"] for o in options}
    lines = [f"👥 <b>Голоса в открытом опросе</b>\n<b>{escape(poll['title'])}</b>", ""]
    ptype = _poll_type(poll)
    if ptype == "availability":
        def _fmt_mask(mask: int) -> str:
            picks = [slot_label(i) for i in range(len(SLOT_HOURS)) if int(mask) & (1 << i)]
            return ", ".join(picks) if picks else "—"

        sc = normalize_scope(poll.get("avail_scope"))
        rows_db = await db.get_avail_poll_open_responses(poll_id)
        if not rows_db:
            lines.append("<i>Пока никто не отметил время.</i>")
        for r in rows_db:
            uid = int(r["voter_telegram_id"])
            name = f"@{escape(r['username'])}" if r.get("username") else f"ID {uid}"
            tz_str = format_utc_offset(int(r.get("utc_offset_hours", 3)))
            parts = []
            if sc in ("weekend", "both"):
                parts.append(f"Сб: {_fmt_mask(r.get('sat_mask', 0))}")
                parts.append(f"Вс: {_fmt_mask(r.get('sun_mask', 0))}")
            if sc in ("weekday", "both"):
                parts.append(f"Пн–Пт: {_fmt_mask(r.get('wd_mask', 0))}")
            lines.append(f"• {name} ({tz_str}) — {'; '.join(parts)}")
            if len("\n".join(lines)) > 3600:
                lines.append("… (список обрезан из-за лимита длины)")
                break
    elif ptype == "schulze":
        rows_db = await db.get_mj_open_schulze_ballots(poll_id)
        by_user: Dict[int, Dict] = {}
        for r in rows_db:
            uid = int(r["voter_telegram_id"])
            entry = by_user.setdefault(uid, {"username": r.get("username"), "order": []})
            entry["order"].append(opt_labels.get(int(r["option_id"]), "?"))
        for uid, info in by_user.items():
            name = f"@{escape(info['username'])}" if info.get("username") else f"ID {uid}"
            o_line = " → ".join(escape(lbl[:18]) for lbl in info["order"])
            lines.append(f"• {name} — {o_line}")
            if len("\n".join(lines)) > 3600:
                lines.append("… (список обрезан из-за лимита длины)")
                break
    else:
        rows_db = await db.get_mj_open_ballots(poll_id)
        by_user: Dict[int, Dict] = {}
        for r in rows_db:
            uid = int(r["voter_telegram_id"])
            entry = by_user.setdefault(uid, {"username": r.get("username"), "grades": []})
            entry["grades"].append((opt_labels.get(int(r["option_id"]), "?"), int(r["grade"])))
        for uid, info in by_user.items():
            name = f"@{escape(info['username'])}" if info.get("username") else f"ID {uid}"
            g_line = ", ".join(f"{escape(lbl[:18])}: <b>{g}</b>" for lbl, g in info["grades"])
            lines.append(f"• {name} — {g_line}")
            if len("\n".join(lines)) > 3600:
                lines.append("… (список обрезан из-за лимита длины)")
                break

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ К итогам", callback_data=PollAction(action="res", poll_id=poll_id).pack())
    ]])
    await _safe_edit_or_send(callback, "\n".join(lines), kb)


@router.callback_query(PollAction.filter(F.action == "pub"))
async def cb_poll_publish(callback: CallbackQuery, callback_data: PollAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer("Публиковать в основной чат могут только администраторы.", show_alert=True)
        return
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or poll["status"] != "active":
        await callback.answer("Опрос недоступен для публикации.", show_alert=True)
        return
    if poll.get("group_message_id"):
        await callback.answer("Уже опубликовано в группе.", show_alert=False)
        return
    try:
        sent = await _publish_poll_to_group(callback.bot, poll_id)
        if sent:
            await callback.answer("✅ Опубликовано в основном чате!", show_alert=False)
        else:
            await callback.answer("Не удалось опубликовать (проверьте MAIN_GROUP_ID).", show_alert=True)
    except Exception as e:
        logger.error(f"Failed to publish poll {poll_id}: {e}")
        await callback.answer("Ошибка публикации в группу.", show_alert=True)
    await show_poll_card(callback, poll_id)


@router.callback_query(PollAction.filter(F.action == "cls_ask"))
async def cb_poll_close_ask(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or not await _can_manage_poll(callback.from_user.id, poll):
        await callback.answer("Нет прав.", show_alert=True)
        return
    await callback.answer()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔒 Да, завершить опрос", callback_data=PollAction(action="cls_yes", poll_id=poll_id).pack())],
            [InlineKeyboardButton(text="↩️ Отмена", callback_data=PollAction(action="view", poll_id=poll_id).pack())],
        ]
    )
    await _safe_edit_or_send(
        callback,
        f"Завершить голосование <b>{escape(poll['title'])}</b>?\nНовые голоса приниматься не будут, итоги будут зафиксированы.",
        kb,
    )


@router.callback_query(PollAction.filter(F.action == "cls_yes"))
async def cb_poll_close_yes(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or not await _can_manage_poll(callback.from_user.id, poll):
        await callback.answer("Нет прав.", show_alert=True)
        return

    closed = await db.close_mj_poll(poll_id)
    if not closed:
        await callback.answer("Опрос уже завершён.", show_alert=False)
        await _show_results(callback, poll_id)
        return

    poll_closed = dict(poll, status="closed")
    final_html, _ = await _build_results_html(poll_closed)

    if poll.get("group_chat_id") and poll.get("group_message_id"):
        try:
            await callback.bot.edit_message_text(
                chat_id=int(poll["group_chat_id"]),
                message_id=int(poll["group_message_id"]),
                text=final_html,
                reply_markup=None,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.debug(f"Could not update closed group poll card {poll_id}: {e}")

    await callback.answer("🏁 Голосование завершено!")
    await _show_results(callback, poll_id)


@router.callback_query(PollAction.filter(F.action == "del_ask"))
async def cb_poll_delete_ask(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or not await _can_manage_poll(callback.from_user.id, poll):
        await callback.answer("Нет прав.", show_alert=True)
        return
    await callback.answer()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🗑 Да, удалить навсегда", callback_data=PollAction(action="del_yes", poll_id=poll_id).pack())],
            [InlineKeyboardButton(text="↩️ Отмена", callback_data=PollAction(action="view", poll_id=poll_id).pack())],
        ]
    )
    await _safe_edit_or_send(
        callback,
        f"Удалить опрос <b>{escape(poll['title'])}</b> вместе со всеми голосами?",
        kb,
    )


@router.callback_query(PollAction.filter(F.action == "del_yes"))
async def cb_poll_delete_yes(callback: CallbackQuery, callback_data: PollAction):
    poll_id = callback_data.poll_id
    poll = await db.get_mj_poll(poll_id)
    if not poll or not await _can_manage_poll(callback.from_user.id, poll):
        await callback.answer("Нет прав.", show_alert=True)
        return
    await db.delete_mj_poll(poll_id)
    await callback.answer("🗑 Опрос удалён")
    await show_polls_menu(callback, page=0)


# ---------------------------------------------------------------------------
# Мастер создания опроса (FSM в ЛС)
# ---------------------------------------------------------------------------

def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ Отмена", callback_data=PollAction(action="cancel").pack())
    ]])


async def _show_creation_preview(target: Message | CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    title = data.get("title", "")
    description = data.get("description")
    options = data.get("options", [])
    is_anon = bool(data.get("is_anonymous", True))
    user_is_admin = await is_admin(target.from_user.id)

    ptype = data.get("poll_type")
    if ptype not in ("mj", "schulze", "availability"):
        ptype = "mj"
    sc = normalize_scope(data.get("avail_scope"))
    lines = [
        "📝 <b>Проверьте голосование перед созданием</b>",
        "",
        f"<b>{escape(title)}</b>",
    ]
    if description:
        lines.append(f"<i>{escape(description)}</i>")
    lines.append(f"Режим: <b>{'🔒 анонимное' if is_anon else '👥 открытое'}</b> · Метод: <b>{_poll_type_label(ptype)}</b>")
    if ptype == "availability":
        lines.append(f"Дни: <b>{scope_label(sc)}</b> · 9 слотов по 2 часа (06:00–00:00 по времени участника)")
        lines.append("<i>Участник сначала выбирает свой часовой пояс, затем отмечает удобные окна. Итог — тепловая карта по MSK.</i>")
    else:
        lines.append("")
        for idx, opt in enumerate(options, start=1):
            lines.append(f"{idx}. {escape(opt)}")

    if ptype == "availability":
        rows: List[List[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(text="✏️ Название", callback_data=PollAction(action="d_ed", page=1).pack()),
                InlineKeyboardButton(text="✏️ Вопрос", callback_data=PollAction(action="d_ed", page=2).pack()),
            ],
            [InlineKeyboardButton(
                text=f"📅 Дни: {scope_label(sc)} (сменить)",
                callback_data=PollAction(action="d_sc").pack(),
            )],
        ]
    else:
        rows = [
            [
                InlineKeyboardButton(text="✏️ Название", callback_data=PollAction(action="d_ed", page=1).pack()),
                InlineKeyboardButton(text="✏️ Вопрос", callback_data=PollAction(action="d_ed", page=2).pack()),
                InlineKeyboardButton(text="✏️ Варианты", callback_data=PollAction(action="d_ed", page=3).pack()),
            ],
            [InlineKeyboardButton(
                text="🔄 Метод: Шульце (переключить на 1–5)" if ptype == "schulze" else "🔄 Метод: 1–5 (переключить на Шульце)",
                callback_data=PollAction(action="d_type").pack(),
            )],
        ]
    rows.extend([
        [InlineKeyboardButton(
            text="🔒 Анонимность: ВКЛ (сделать открытым)" if is_anon else "👥 Анонимность: ВЫКЛ (сделать анонимным)",
            callback_data=PollAction(action="anon").pack(),
        )],
        [InlineKeyboardButton(text="✅ Создать опрос", callback_data=PollAction(action="go").pack())],
    ])
    if user_is_admin:
        rows.append([
            InlineKeyboardButton(text="📢 Создать и сразу в основной чат", callback_data=PollAction(action="go_pub").pack())
        ])
    rows.append([
        InlineKeyboardButton(text="❌ Отмена", callback_data=PollAction(action="cancel").pack())
    ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(PollAction.filter(F.action == "new"))
async def cb_poll_new(callback: CallbackQuery, state: FSMContext):
    await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    await callback.answer()
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔢 Ранжирование (Метод Шульца)", callback_data=PollAction(action="type", page=2).pack())],
            [InlineKeyboardButton(text="📊 Оценки 1–5 (Majority Judgment)", callback_data=PollAction(action="type", page=1).pack())],
            [InlineKeyboardButton(text="🕐 Удобное время (тепловая карта MSK)", callback_data=PollAction(action="type", page=3).pack())],
            [InlineKeyboardButton(text="❌ Отмена", callback_data=PollAction(action="cancel").pack())],
        ]
    )
    await _safe_edit_or_send(
        callback,
        "📝 <b>Новое голосование</b>\n\nВыберите метод подсчёта:\n"
        "• <b>Метод Шульца</b> — участники кликают варианты по порядку (1-й, 2-й, 3-й…); отлично для выбора одного/лучших проектов или лабораторий.\n"
        "• <b>Majority Judgment</b> — каждый ставит оценку 1–5, побеждает лучшая медиана.\n"
        "• <b>Удобное время</b> — участники указывают свой часовой пояс и отмечают 2-часовые слоты (06:00–00:00); бот строит тепловую карту и топ-3 окна по MSK.",
        kb,
    )


@router.callback_query(PollAction.filter(F.action == "type"))
async def cb_poll_pick_type(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    if callback_data.page == 3:
        ptype = "availability"
        total_steps = 2
    elif callback_data.page == 2:
        ptype = "schulze"
        total_steps = 3
    else:
        ptype = "mj"
        total_steps = 3
    await callback.answer()
    await state.clear()
    await state.set_state(PollCreationStates.waiting_for_title)
    await state.update_data(is_anonymous=True, poll_type=ptype, avail_scope="weekend")
    await _safe_edit_or_send(
        callback,
        f"📝 <b>Новое голосование ({_poll_type_label(ptype)})</b>\n\nШаг 1 из {total_steps} — напишите <b>название</b> голосования:",
        _cancel_kb(),
    )


@router.callback_query(PollAction.filter(F.action == "d_type"), PollCreationStates.waiting_for_settings)
async def cb_poll_draft_toggle_type(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if data.get("poll_type") == "availability":
        await callback.answer("Для опроса времени смена метода недоступна.")
        return
    await callback.answer()
    cur = "schulze" if data.get("poll_type") == "schulze" else "mj"
    await state.update_data(poll_type="mj" if cur == "schulze" else "schulze")
    await _show_creation_preview(callback, state)


@router.callback_query(PollAction.filter(F.action == "d_sc"), PollCreationStates.waiting_for_settings)
async def cb_poll_draft_cycle_scope(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    new_sc = next_scope(data.get("avail_scope"))
    await state.update_data(avail_scope=new_sc)
    await callback.answer(f"Дни: {scope_label(new_sc)}")
    await _show_creation_preview(callback, state)


@router.callback_query(PollAction.filter(F.action == "cancel"), StateFilter("*"))
async def cb_poll_create_cancel(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Отменено")
    await state.clear()
    if await is_admin(callback.from_user.id):
        await show_polls_menu(callback, page=0)
    else:
        await _safe_edit_or_send(callback, "Отменено.")


@router.message(PollCreationStates.waiting_for_title, F.chat.type == "private", F.text)
async def msg_poll_title(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        await message.answer(ADMIN_ONLY_MSG)
        return
    title = (message.text or "").strip()
    if len(title) < 3:
        await message.answer("Название слишком короткое — напишите хотя бы 3 символа:", reply_markup=_cancel_kb())
        return
    if len(title) > MAX_TITLE_LEN:
        title = title[:MAX_TITLE_LEN].rstrip()
    await state.update_data(title=title)
    await state.set_state(PollCreationStates.waiting_for_description)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⏭ Пропустить вопрос", callback_data=PollAction(action="skip_desc").pack())],
            [InlineKeyboardButton(text="❌ Отмена", callback_data=PollAction(action="cancel").pack())],
        ]
    )
    _tdata = await state.get_data()
    _total_steps = 2 if _tdata.get("poll_type") == "availability" else 3
    await message.answer(
        f"Шаг 2 из {_total_steps} — задайте <b>вопрос</b> или краткое описание (можно пропустить):",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(PollAction.filter(F.action == "skip_desc"), PollCreationStates.waiting_for_description)
async def cb_poll_skip_desc(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(description=None)
    data = await state.get_data()
    if data.get("poll_type") == "availability":
        await state.update_data(options=[])
        await state.set_state(PollCreationStates.waiting_for_settings)
        await _show_creation_preview(callback, state)
        return
    await state.set_state(PollCreationStates.waiting_for_options)
    await _safe_edit_or_send(
        callback,
        "Шаг 3 из 3 — отправьте <b>варианты одним сообщением, по одному в строке</b> (от 2 до 20):\n\n"
        "<i>Например:\nПицца\nСуши\nБургеры</i>",
        _cancel_kb(),
    )


@router.message(PollCreationStates.waiting_for_description, F.chat.type == "private", F.text)
async def msg_poll_description(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        await message.answer(ADMIN_ONLY_MSG)
        return
    desc = (message.text or "").strip()
    if len(desc) > MAX_DESC_LEN:
        desc = desc[:MAX_DESC_LEN].rstrip()
    await state.update_data(description=desc or None)
    data = await state.get_data()
    if data.get("poll_type") == "availability":
        await state.update_data(options=[])
        await state.set_state(PollCreationStates.waiting_for_settings)
        await _show_creation_preview(message, state)
        return
    await state.set_state(PollCreationStates.waiting_for_options)
    await message.answer(
        "Шаг 3 из 3 — отправьте <b>варианты одним сообщением, по одному в строке</b> (от 2 до 20):\n\n"
        "<i>Например:\nПицца\nСуши\nБургеры</i>",
        reply_markup=_cancel_kb(),
        parse_mode="HTML",
    )


@router.message(PollCreationStates.waiting_for_options, F.chat.type == "private", F.text)
async def msg_poll_options(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        await message.answer(ADMIN_ONLY_MSG)
        return
    options = _parse_options_text(message.text or "")
    if len(options) < MIN_OPTIONS:
        await message.answer(
            f"Нужно минимум <b>{MIN_OPTIONS}</b> разных варианта, каждый с новой строки. Попробуйте ещё раз:",
            reply_markup=_cancel_kb(),
            parse_mode="HTML",
        )
        return
    if len(options) > MAX_OPTIONS:
        await message.answer(
            f"Максимум <b>{MAX_OPTIONS}</b> вариантов (получено {len(options)}). Сократите список и отправьте снова:",
            reply_markup=_cancel_kb(),
            parse_mode="HTML",
        )
        return
    await state.update_data(options=options)
    await state.set_state(PollCreationStates.waiting_for_settings)
    await _show_creation_preview(message, state)


@router.callback_query(PollAction.filter(F.action == "anon"), PollCreationStates.waiting_for_settings)
async def cb_poll_toggle_anon(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    await state.update_data(is_anonymous=not bool(data.get("is_anonymous", True)))
    await _show_creation_preview(callback, state)


async def _finalize_create_poll(callback: CallbackQuery, state: FSMContext, publish_now: bool) -> None:
    if not await is_admin(callback.from_user.id):
        await state.clear()
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    data = await state.get_data()
    title = data.get("title")
    ptype = data.get("poll_type")
    if ptype not in ("mj", "schulze", "availability"):
        ptype = "mj"
    options = [] if ptype == "availability" else (data.get("options") or [])
    if not title or (ptype != "availability" and len(options) < MIN_OPTIONS):
        await callback.answer("Сессия создания устарела, начните заново.", show_alert=True)
        await state.clear()
        await show_polls_menu(callback, page=0)
        return

    user = await ensure_user_exists(callback.from_user.id, callback.from_user.username, callback.from_user.is_bot)
    user_row = user if isinstance(user, dict) and user.get("id") else await db.get_user(telegram_id=callback.from_user.id)
    poll_id = await db.create_mj_poll(
        creator_user_id=int(user_row["id"]),
        title=title,
        options=options,
        description=data.get("description"),
        is_anonymous=bool(data.get("is_anonymous", True)),
        poll_type=ptype,
        avail_scope=normalize_scope(data.get("avail_scope")),
    )
    await state.clear()

    if publish_now and await is_admin(callback.from_user.id):
        try:
            await _publish_poll_to_group(callback.bot, poll_id)
            await callback.answer("✅ Опрос создан и опубликован в основном чате!")
        except Exception as e:
            logger.error(f"Could not publish newly created poll {poll_id}: {e}")
            await callback.answer("✅ Опрос создан (но публикация в группу не удалась).", show_alert=True)
    else:
        await callback.answer("✅ Опрос создан!")

    await show_poll_card(callback, poll_id)


@router.callback_query(PollAction.filter(F.action == "go"), PollCreationStates.waiting_for_settings)
async def cb_poll_create_go(callback: CallbackQuery, state: FSMContext):
    await _finalize_create_poll(callback, state, publish_now=False)


@router.callback_query(PollAction.filter(F.action == "go_pub"), PollCreationStates.waiting_for_settings)
async def cb_poll_create_go_pub(callback: CallbackQuery, state: FSMContext):
    await _finalize_create_poll(callback, state, publish_now=True)


# ---------------------------------------------------------------------------
# Редактирование неопубликованного опроса и черновика
# ---------------------------------------------------------------------------

FIELD_BY_PAGE = {1: "title", 2: "description", 3: "options"}


async def _show_poll_edit_menu(target: Message | CallbackQuery, poll_id: int) -> None:
    poll = await db.get_mj_poll(poll_id)
    if not poll:
        await show_polls_menu(target, page=0)
        return
    if poll["status"] != "active" or poll.get("group_message_id"):
        await _safe_edit_or_send(
            target,
            "ℹ️ Редактировать можно только активные опросы, которые ещё не опубликованы в группе.",
            InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⬅️ К опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack())
            ]]),
        )
        return

    options = await db.get_mj_poll_options(poll_id)
    voters_count = await db.get_mj_voters_count(poll_id)
    is_anon = bool(poll.get("is_anonymous", True))
    ptype = _poll_type(poll)
    q_text = escape(poll["description"]) if poll.get("description") else "<i>не задан</i>"

    sc = normalize_scope(poll.get("avail_scope"))
    lines = [
        "✏️ <b>Редактирование опроса</b>",
        "",
        f"<b>Название:</b> {escape(poll['title'])}",
        f"<b>Вопрос:</b> {q_text}",
        f"<b>Метод:</b> {_poll_type_label(ptype)}",
        f"<b>Режим:</b> {'🔒 анонимное' if is_anon else '👥 открытое'}",
    ]
    if ptype == "availability":
        lines.append(f"<b>Дни:</b> {scope_label(sc)} (слоты 06:00–00:00 по времени участника)")
        if voters_count > 0:
            lines.append("")
            lines.append(f"<i>Уже ответило: {voters_count} чел. Переключение набора дней заблокировано, чтобы не исказить результаты.</i>")
    else:
        lines.append(f"<b>Варианты ({len(options)}):</b>")
        for idx, opt in enumerate(options, start=1):
            lines.append(f"{idx}. {escape(opt['label'])}")
        if voters_count > 0:
            lines.append("")
            lines.append(f"<i>Уже проголосовало: {voters_count} чел. Список вариантов заблокирован, чтобы не потерять голоса.</i>")

    rows: List[List[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="✏️ Название", callback_data=PollAction(action="ed_f", poll_id=poll_id, page=1).pack()),
            InlineKeyboardButton(text="✏️ Вопрос", callback_data=PollAction(action="ed_f", poll_id=poll_id, page=2).pack()),
        ],
    ]
    if voters_count == 0:
        if ptype == "availability":
            rows.append([
                InlineKeyboardButton(
                    text=f"📅 Дни: {scope_label(sc)} (сменить)",
                    callback_data=PollAction(action="ed_sc", poll_id=poll_id).pack(),
                )
            ])
        else:
            rows.append([
                InlineKeyboardButton(text="✏️ Изменить варианты", callback_data=PollAction(action="ed_f", poll_id=poll_id, page=3).pack())
            ])
            rows.append([
                InlineKeyboardButton(
                    text="🔄 Метод: Шульце → 1–5" if ptype == "schulze" else "🔄 Метод: 1–5 → Шульце",
                    callback_data=PollAction(action="ed_t", poll_id=poll_id).pack(),
                )
            ])
    if poll.get("description"):
        rows.append([
            InlineKeyboardButton(text="🗑 Убрать вопрос", callback_data=PollAction(action="ed_clr", poll_id=poll_id).pack())
        ])
    rows.append([
        InlineKeyboardButton(
            text="🔒 Анонимность: ВКЛ (сделать открытым)" if is_anon else "👥 Анонимность: ВЫКЛ (сделать анонимным)",
            callback_data=PollAction(action="ed_a", poll_id=poll_id).pack(),
        )
    ])
    rows.append([
        InlineKeyboardButton(text="⬅️ Назад к опросу", callback_data=PollAction(action="view", poll_id=poll_id).pack())
    ])

    await _safe_edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


def _edit_cancel_kb(poll_id: int, mode: str) -> InlineKeyboardMarkup:
    cb = (
        PollAction(action="d_back").pack()
        if mode == "draft"
        else PollAction(action="edit", poll_id=poll_id).pack()
    )
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Назад", callback_data=cb)
    ]])


@router.callback_query(PollAction.filter(F.action == "edit"))
async def cb_poll_edit_menu(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await _show_poll_edit_menu(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "ed_t"))
async def cb_poll_edit_toggle_type(callback: CallbackQuery, callback_data: PollAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active" or poll.get("group_message_id"):
        await callback.answer("Нельзя изменить этот опрос.", show_alert=True)
        return
    if _poll_type(poll) == "availability":
        await callback.answer("Для опроса времени смена метода недоступна.", show_alert=True)
        return
    if await db.get_mj_voters_count(callback_data.poll_id) > 0:
        await callback.answer("Уже есть голоса — метод менять нельзя.", show_alert=True)
        return
    new_type = "mj" if _poll_type(poll) == "schulze" else "schulze"
    await db.update_mj_poll_meta(callback_data.poll_id, poll_type=new_type)
    await callback.answer(f"Метод: {_poll_type_label(new_type)}")
    await _show_poll_edit_menu(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "ed_sc"))
async def cb_poll_edit_cycle_scope(callback: CallbackQuery, callback_data: PollAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active" or poll.get("group_message_id") or _poll_type(poll) != "availability":
        await callback.answer("Нельзя изменить этот опрос.", show_alert=True)
        return
    if await db.get_mj_voters_count(callback_data.poll_id) > 0:
        await callback.answer("Уже есть ответы — набор дней менять нельзя.", show_alert=True)
        return
    new_sc = next_scope(poll.get("avail_scope"))
    await db.update_mj_poll_meta(callback_data.poll_id, avail_scope=new_sc)
    await callback.answer(f"Дни: {scope_label(new_sc)}")
    await _show_poll_edit_menu(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "ed_a"))
async def cb_poll_edit_toggle_anon(callback: CallbackQuery, callback_data: PollAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    poll = await db.get_mj_poll(callback_data.poll_id)
    if not poll or poll["status"] != "active" or poll.get("group_message_id"):
        await callback.answer("Нельзя изменить этот опрос.", show_alert=True)
        return
    await db.update_mj_poll_meta(callback_data.poll_id, is_anonymous=not bool(poll.get("is_anonymous", True)))
    await callback.answer("Режим обновлён")
    await _show_poll_edit_menu(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "ed_clr"))
async def cb_poll_edit_clear_question(callback: CallbackQuery, callback_data: PollAction):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    updated = await db.update_mj_poll_meta(callback_data.poll_id, description=None)
    await callback.answer("Вопрос убран" if updated else "Нельзя изменить этот опрос.", show_alert=not updated)
    await _show_poll_edit_menu(callback, callback_data.poll_id)


@router.callback_query(PollAction.filter(F.action == "ed_f"))
async def cb_poll_edit_field_start(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    poll_id = callback_data.poll_id
    field = FIELD_BY_PAGE.get(callback_data.page)
    poll = await db.get_mj_poll(poll_id)
    if not field or not poll or poll["status"] != "active" or poll.get("group_message_id"):
        await callback.answer("Редактирование недоступно.", show_alert=True)
        return

    if field == "options":
        if _poll_type(poll) == "availability":
            await callback.answer("В опросе времени слоты фиксированы (06:00–00:00).", show_alert=True)
            return
        voters = await db.get_mj_voters_count(poll_id)
        if voters > 0:
            await callback.answer("Уже есть голоса — список вариантов менять нельзя.", show_alert=True)
            return
        options = await db.get_mj_poll_options(poll_id)
        cur_text = "\n".join(o["label"] for o in options)
        prompt = (
            "Отправьте новый список вариантов (по одному в строке, от 2 до 20).\n\n"
            f"<b>Текущий список (можно скопировать):</b>\n<code>{escape(cur_text)}</code>"
        )
    elif field == "title":
        prompt = f"Введите новое <b>название</b> голосования:\n\nТекущее: <code>{escape(poll['title'])}</code>"
    else:
        cur_q = poll.get("description") or ""
        cur_block = f"\n\nТекущий: <code>{escape(cur_q)}</code>" if cur_q else ""
        prompt = f"Задайте новый <b>вопрос</b> (или опишите суть выбора / проблемы):{cur_block}"

    await callback.answer()
    await state.set_state(PollEditStates.waiting_for_value)
    await state.update_data(edit_poll_id=poll_id, edit_field=field, edit_mode="saved")
    await _safe_edit_or_send(callback, prompt, _edit_cancel_kb(poll_id, "saved"))


@router.callback_query(PollAction.filter(F.action == "d_ed"), PollCreationStates.waiting_for_settings)
async def cb_poll_draft_edit_start(callback: CallbackQuery, callback_data: PollAction, state: FSMContext):
    if not await is_admin(callback.from_user.id):
        await state.clear()
        await callback.answer(ADMIN_ONLY_MSG, show_alert=True)
        return
    field = FIELD_BY_PAGE.get(callback_data.page)
    if not field:
        await callback.answer()
        return
    data = await state.get_data()
    if field == "options" and data.get("poll_type") == "availability":
        await callback.answer("В опросе времени слоты фиксированы (06:00–00:00).", show_alert=True)
        return
    if field == "title":
        prompt = f"Введите новое <b>название</b> голосования:\n\nТекущее: <code>{escape(data.get('title', ''))}</code>"
    elif field == "description":
        cur_q = data.get("description") or ""
        cur_block = f"\n\nТекущий: <code>{escape(cur_q)}</code>" if cur_q else ""
        prompt = f"Задайте новый <b>вопрос</b> (или опишите суть выбора / проблемы):{cur_block}"
    else:
        cur_text = "\n".join(data.get("options") or [])
        prompt = (
            "Отправьте новый список вариантов (по одному в строке, от 2 до 20).\n\n"
            f"<b>Текущий список (можно скопировать):</b>\n<code>{escape(cur_text)}</code>"
        )
    await callback.answer()
    await state.update_data(edit_field=field, edit_mode="draft")
    await state.set_state(PollEditStates.waiting_for_value)
    kb_rows = [[InlineKeyboardButton(text="↩️ Назад", callback_data=PollAction(action="d_back").pack())]]
    if field == "description" and data.get("description"):
        kb_rows.insert(0, [InlineKeyboardButton(text="🗑 Убрать вопрос", callback_data=PollAction(action="d_clr").pack())])
    await _safe_edit_or_send(callback, prompt, InlineKeyboardMarkup(inline_keyboard=kb_rows))


@router.callback_query(PollAction.filter(F.action == "d_back"), PollEditStates.waiting_for_value)
async def cb_poll_draft_edit_back(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(PollCreationStates.waiting_for_settings)
    await _show_creation_preview(callback, state)


@router.callback_query(PollAction.filter(F.action == "d_clr"), PollEditStates.waiting_for_value)
async def cb_poll_draft_clear_question(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Вопрос убран")
    await state.update_data(description=None)
    await state.set_state(PollCreationStates.waiting_for_settings)
    await _show_creation_preview(callback, state)


@router.message(PollEditStates.waiting_for_value, F.chat.type == "private", F.text)
async def msg_poll_edit_value(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        await state.clear()
        await message.answer(ADMIN_ONLY_MSG)
        return
    data = await state.get_data()
    mode = data.get("edit_mode", "saved")
    field = data.get("edit_field")
    poll_id = int(data.get("edit_poll_id") or 0)
    raw = (message.text or "").strip()

    if field == "title":
        if len(raw) < 3:
            await message.answer("Название слишком короткое — минимум 3 символа:", reply_markup=_edit_cancel_kb(poll_id, mode))
            return
        new_val = raw[:MAX_TITLE_LEN].rstrip()
        if mode == "draft":
            await state.update_data(title=new_val)
            await state.set_state(PollCreationStates.waiting_for_settings)
            await _show_creation_preview(message, state)
            return
        ok = await db.update_mj_poll_meta(poll_id, title=new_val)
    elif field == "description":
        new_val = raw[:MAX_DESC_LEN].rstrip() or None
        if mode == "draft":
            await state.update_data(description=new_val)
            await state.set_state(PollCreationStates.waiting_for_settings)
            await _show_creation_preview(message, state)
            return
        ok = await db.update_mj_poll_meta(poll_id, description=new_val)
    elif field == "options":
        options = _parse_options_text(raw)
        if len(options) < MIN_OPTIONS:
            await message.answer(
                f"Нужно минимум <b>{MIN_OPTIONS}</b> разных варианта, каждый с новой строки. Попробуйте ещё раз:",
                reply_markup=_edit_cancel_kb(poll_id, mode),
                parse_mode="HTML",
            )
            return
        if len(options) > MAX_OPTIONS:
            await message.answer(
                f"Максимум <b>{MAX_OPTIONS}</b> вариантов (получено {len(options)}). Сократите список и отправьте снова:",
                reply_markup=_edit_cancel_kb(poll_id, mode),
                parse_mode="HTML",
            )
            return
        if mode == "draft":
            await state.update_data(options=options)
            await state.set_state(PollCreationStates.waiting_for_settings)
            await _show_creation_preview(message, state)
            return
        ok = await db.replace_mj_poll_options(poll_id, options)
    else:
        await state.clear()
        await show_polls_menu(message, page=0)
        return

    await state.clear()
    if ok:
        await message.answer("✅ Сохранено!")
    else:
        await message.answer("ℹ️ Не удалось обновить (возможно, опрос уже опубликован или появились голоса).")
    await _show_poll_edit_menu(message, poll_id)

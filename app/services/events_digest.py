# app/services/events_digest.py
import html
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import CURRENCY_SYMBOL, GENERAL_ACTIVITY_ID, MAIN_GROUP_ID
from app.database import db
from app.utils import format_amount, normalize_schedule_overrides, parse_weekdays

logger = logging.getLogger(__name__)

MOSCOW_TZ = ZoneInfo("Europe/Moscow")
WEEKDAYS_FULL_RU = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]
WEEKDAYS_SHORT_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def collect_weekly_occurrences(
    events: list[dict],
    now: datetime | None = None,
    days: int = 7,
) -> list[tuple[datetime, dict]]:
    """
    Собирает все предстоящие запуски активных событий на ближайшие `days` дней,
    включая несколько повторений регулярных событий за неделю.
    """
    if now is None:
        now = datetime.now(MOSCOW_TZ)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=MOSCOW_TZ)

    week_ahead = now + timedelta(days=days)
    occurrences: list[tuple[datetime, dict]] = []

    for event in events:
        event_type = event.get("event_type")
        if event_type == "single":
            ev_dt = event.get("event_date")
            if isinstance(ev_dt, datetime):
                ev_dt = ev_dt.replace(tzinfo=MOSCOW_TZ) if ev_dt.tzinfo is None else ev_dt.astimezone(MOSCOW_TZ)
                if now <= ev_dt <= week_ahead:
                    occurrences.append((ev_dt, event))
        elif event_type == "recurring":
            weekdays = parse_weekdays(event.get("weekday"))
            event_time = event.get("event_time")
            end_date = event.get("end_date")
            last_run = event.get("last_run")
            last_run_dt = None
            if isinstance(last_run, datetime):
                last_run_dt = last_run.replace(tzinfo=MOSCOW_TZ) if last_run.tzinfo is None else last_run.astimezone(MOSCOW_TZ)
            if not weekdays or not event_time:
                continue

            overrides_map = normalize_schedule_overrides(event.get("schedule_overrides"))
            scan_start = now.date() - timedelta(days=14)
            scan_end = now.date() + timedelta(days=days + 14)

            candidate_orig_dates = set()
            cur_d = scan_start
            while cur_d <= scan_end:
                if cur_d.weekday() in weekdays and (end_date is None or cur_d <= end_date):
                    candidate_orig_dates.add(cur_d)
                cur_d += timedelta(days=1)

            for orig_d, ov in overrides_map.items():
                if orig_d.weekday() not in weekdays:
                    continue
                if end_date is not None and orig_d > end_date:
                    continue
                if not ov.get("is_cancelled") and ov.get("new_datetime") is not None:
                    candidate_orig_dates.add(orig_d)

            for orig_d in sorted(candidate_orig_dates):
                base_dt = datetime.combine(orig_d, event_time, tzinfo=MOSCOW_TZ)
                ov = overrides_map.get(orig_d)
                if ov and ov.get("is_cancelled"):
                    continue
                if ov and ov.get("new_datetime") is not None:
                    candidate_dt = ov["new_datetime"]
                    is_rescheduled = (candidate_dt != base_dt)
                else:
                    candidate_dt = base_dt
                    is_rescheduled = False

                if last_run_dt is not None:
                    delta_since_last = (candidate_dt - last_run_dt).total_seconds()
                    if -300 <= delta_since_last <= 60:
                        continue
                elif isinstance(last_run, type(now.date())) and not isinstance(last_run, datetime):
                    if candidate_dt.date() == last_run:
                        continue

                if now <= candidate_dt <= week_ahead:
                    ev_payload = dict(event)
                    if is_rescheduled:
                        ev_payload["_is_rescheduled"] = True
                        ev_payload["_original_date"] = orig_d
                    occurrences.append((candidate_dt, ev_payload))

    occurrences.sort(key=lambda item: (item[0], int(item[1].get("id") or 0)))
    return occurrences


def _format_price_label(raw_val, currency_symbol: str) -> str:
    try:
        dec = Decimal(str(raw_val if raw_val is not None else 0))
    except Exception:
        return "Бесплатно"
    if dec <= 0:
        return "Бесплатно"
    return f"{format_amount(dec)} {currency_symbol}"


def format_weekly_digest_html(
    occurrences: list[tuple[datetime, dict]],
    bot_username: str,
    currency_symbol: str = CURRENCY_SYMBOL,
    now: datetime | None = None,
    template: str | None = None,
) -> str:
    """Форматирует HTML-пост еженедельного расписания событий для группы по настраиваемому шаблону."""
    from app.lexicon import LEXICON_RU

    if now is None:
        now = datetime.now(MOSCOW_TZ)

    end_date = (now + timedelta(days=7)).date()
    period_str = f"{now.strftime('%d.%m')} – {end_date.strftime('%d.%m')}"

    raw_template = (template or "").strip() or LEXICON_RU["default_events_digest_template"]
    wrapper_overhead = len(raw_template) + 120
    max_body_len = max(1500, 3850 - wrapper_overhead)

    lines: list[str] = []
    current_day = None
    truncated_count = 0

    for idx, (dt, event) in enumerate(occurrences):
        day = dt.date()
        day_header = ""
        if day != current_day:
            prefix_nl = "\n\n" if current_day is not None else ""
            current_day = day
            day_name = WEEKDAYS_FULL_RU[day.weekday()]
            day_header = f"{prefix_nl}📌 <b>{day_name}, {day.strftime('%d.%m')}</b>"

        time_str = dt.strftime("%H:%M")
        raw_title = event.get("name") or event.get("activity_name") or "Событие"
        title = html.escape(str(raw_title))
        raw_act = event.get("activity_name") or ""
        act_name = html.escape(str(raw_act))
        activity_id = event.get("activity_id")

        act_suffix = ""
        if act_name and act_name != title and activity_id != GENERAL_ACTIVITY_ID:
            act_suffix = f" <i>({act_name})</i>"

        sub_label = _format_price_label(event.get("cost"), currency_symbol)
        allow_single = bool(event.get("allow_manual_registration"))
        single_val = event.get("single_cost")
        if single_val is None:
            single_val = event.get("cost")
        single_label = _format_price_label(single_val, currency_symbol)

        event_id = event.get("id")
        link_url = f"https://t.me/{bot_username}?start=event_{event_id}"

        if activity_id == GENERAL_ACTIVITY_ID:
            meta = f"📢 Общее событие ({sub_label}) · участвуют все"
        elif allow_single:
            meta = (
                f"по подписке: {sub_label} · разово: {single_label} · "
                f'<a href="{link_url}">Записаться →</a>'
            )
        else:
            meta = f'по подписке: {sub_label} · <a href="{link_url}">Записаться →</a>'

        resched_badge = " <i>(перенесено)</i>" if event.get("_is_rescheduled") else ""
        entry = f"{day_header}\n• <b>{time_str} МСК</b> — <b>{title}</b>{act_suffix}{resched_badge}\n  {meta}"
        candidate_len = sum(len(part) for part in lines) + len(entry)
        if candidate_len > max_body_len:
            truncated_count = len(occurrences) - idx
            break
        lines.append(entry)

    if truncated_count > 0:
        lines.append(f"\n<i>… и ещё {truncated_count} событий в расписании бота</i>")

    events_list_html = "".join(lines).strip()
    result = raw_template.replace("{period}", period_str)
    if "{events_list}" in result:
        result = result.replace("{events_list}", events_list_html)
    else:
        result = f"{result}\n\n{events_list_html}"
    return result


def build_weekly_digest_keyboard(bot_username: str) -> InlineKeyboardMarkup:
    """Создаёт одну понятную кнопку под постом афиши для перехода к активностям и подпискам в боте."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎨 Активности и подписки",
                    url=f"https://t.me/{bot_username}?start=activities",
                )
            ],
        ]
    )


def should_run_weekly_digest(
    now: datetime,
    enabled: str,
    target_weekday: int,
    target_hour: int,
    target_minute: int,
    last_sent_date: str,
) -> bool:
    """Проверяет, пора ли публиковать еженедельную афишу событий."""
    if str(enabled) != "1":
        return False
    if now.tzinfo is None:
        now = now.replace(tzinfo=MOSCOW_TZ)
    today_iso = now.date().isoformat()
    if last_sent_date == today_iso:
        return False
    if now.weekday() != target_weekday:
        return False
    now_total_min = now.hour * 60 + now.minute
    target_total_min = target_hour * 60 + target_minute
    delta_min = now_total_min - target_total_min
    return 0 <= delta_min <= 15


async def publish_weekly_events_digest(bot: Bot, *, force: bool = False) -> dict:
    """Публикует еженедельную сводку событий в настроенный топик группы и закрепляет её."""
    if not MAIN_GROUP_ID:
        return {"ok": False, "reason": "no_main_group"}

    all_events = await db.get_all_events()
    now = datetime.now(MOSCOW_TZ)
    occurrences = collect_weekly_occurrences(all_events, now=now, days=7)
    if not occurrences:
        return {"ok": False, "reason": "no_events"}

    bot_info = await bot.get_me()
    bot_username = bot_info.username or ""
    if not bot_username:
        return {"ok": False, "reason": "no_bot_username"}

    from app.lexicon import LEXICON_RU
    digest_template = await db.get_setting("events_digest_template", LEXICON_RU["default_events_digest_template"])
    text = format_weekly_digest_html(occurrences, bot_username=bot_username, now=now, template=digest_template)
    keyboard = build_weekly_digest_keyboard(bot_username)

    thread_id_str = await db.get_setting("events_digest_thread_id", "0")
    try:
        thread_id = int(thread_id_str) if thread_id_str and str(thread_id_str) != "0" else None
    except ValueError:
        thread_id = None

    old_pinned_id = await db.get_setting("events_digest_last_pinned_msg_id", "")
    if old_pinned_id and str(old_pinned_id).isdigit():
        try:
            await bot.unpin_chat_message(
                chat_id=MAIN_GROUP_ID,
                message_id=int(old_pinned_id),
            )
        except Exception as unpin_err:
            logger.debug(f"Could not unpin previous digest message {old_pinned_id}: {unpin_err}")

    sent_msg = await bot.send_message(
        chat_id=MAIN_GROUP_ID,
        message_thread_id=thread_id,
        text=text,
        reply_markup=keyboard,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

    pinned = False
    try:
        await bot.pin_chat_message(
            chat_id=MAIN_GROUP_ID,
            message_id=sent_msg.message_id,
            disable_notification=True,
        )
        pinned = True
        await db.set_setting("events_digest_last_pinned_msg_id", str(sent_msg.message_id))
    except Exception as pin_err:
        logger.warning(f"Could not pin weekly digest message {sent_msg.message_id}: {pin_err}")

    if not force:
        await db.set_setting("events_digest_last_sent_date", now.date().isoformat())

    return {
        "ok": True,
        "message_id": sent_msg.message_id,
        "pinned": pinned,
        "events_count": len(occurrences),
        "thread_id": thread_id,
    }


async def check_and_send_weekly_digest(bot: Bot):
    """Периодическая задача планировщика (раз в минуту проверяет день/время публикации афиши)."""
    try:
        enabled = await db.get_setting("events_digest_enabled", "0")
        if str(enabled) != "1":
            return

        weekday_raw = await db.get_setting("events_digest_weekday", "0")
        hour_raw = await db.get_setting("events_digest_hour", "9")
        minute_raw = await db.get_setting("events_digest_minute", "0")
        last_sent_date = await db.get_setting("events_digest_last_sent_date", "")

        target_weekday = int(weekday_raw) if str(weekday_raw).isdigit() else 0
        target_hour = int(hour_raw) if str(hour_raw).isdigit() else 9
        target_minute = int(minute_raw) if str(minute_raw).isdigit() else 0

        now = datetime.now(MOSCOW_TZ)
        if not should_run_weekly_digest(
            now=now,
            enabled=enabled,
            target_weekday=target_weekday,
            target_hour=target_hour,
            target_minute=target_minute,
            last_sent_date=last_sent_date,
        ):
            return

        await db.set_setting("events_digest_last_sent_date", now.date().isoformat())
        res = await publish_weekly_events_digest(bot, force=False)
        if res.get("ok"):
            logger.info(
                f"Weekly events digest published: msg={res['message_id']}, "
                f"pinned={res['pinned']}, events={res['events_count']}, thread={res['thread_id']}"
            )
        else:
            logger.info(f"Weekly events digest skipped: reason={res.get('reason')}")
    except Exception as e:
        logger.error(f"Error in check_and_send_weekly_digest: {e}", exc_info=True)

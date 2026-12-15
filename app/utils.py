# XBalanseBot/app/utils.py
# FULL FILE EMITTED: YES
# v1.5.7
# 2025-08-28 13:24:00
"""
Модуль с утилитами и вспомогательными функциями.

Версия 1.5.7:
- ИСПРАВЛЕНИЕ: В `get_next_run_time` изменена логика сравнения времени.
  - Для разовых событий `>` заменено на `>=` для корректной обработки событий, наступающих в текущую минуту.
  - Для повторяющихся событий `now.time() >= event_time` заменено на `now.time() > event_time`, чтобы событие, назначенное на текущее время, считалось сегодняшним, а не переносилось на неделю.
  - Это исправляет баг, из-за которого планировщик не мог обработать наступившее событие и оно считалось прошедшим.
"""
import logging
from datetime import datetime, timedelta, time, date
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from aiogram import Bot
from app.config import MAIN_GROUP_ID, CURRENCY_SYMBOL, DEV_MODE
from app.database import db

logger = logging.getLogger(__name__)

MOSCOW_TZ = ZoneInfo("Europe/Moscow")

WEEKDAYS_RU = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
WEEKDAYS_FULL_RU = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
WEEKDAYS_SHORT_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

def parse_weekdays(weekday_val: str | int | None) -> list[int]:
    """Парсит значение из БД (строка '0,2', число 0 или None) в отсортированный список int."""
    if weekday_val is None:
        return []
    if isinstance(weekday_val, int):
        return [weekday_val]
    # Если строка (например '0, 2')
    try:
        parts = [int(x.strip()) for x in str(weekday_val).split(',') if x.strip().isdigit()]
        return sorted(list(set(parts)))
    except ValueError:
        return []

def format_weekdays(weekday_val: str | int | None) -> str:
    """Форматирует значение БД в короткую строку, например 'Пн, Ср, Пт'."""
    days = parse_weekdays(weekday_val)
    if not days:
        return "Не задано"
    if len(days) == 7:
        return "Ежедневно"
    return ", ".join([WEEKDAYS_SHORT_RU[d] for d in days])

def format_weekdays_full(weekday_val: str | int | None) -> str:
    """Форматирует дни недели полностью, например 'Понедельник' или 'Понедельник, среда, пятница'."""
    days = parse_weekdays(weekday_val)
    if not days:
        return "Не задано"
    if len(days) == 7:
        return "Ежедневно"
    names = [WEEKDAYS_FULL_RU[d] for d in days]
    return ", ".join([names[0]] + [n.lower() for n in names[1:]])

def format_amount(amount: Decimal) -> str:
    """
    Форматирует сумму для вывода, убирая лишние нули и избегая научной нотации.

    Args:
        amount (Decimal): Сумма для форматирования.

    Returns:
        str: Отформатированная строка.
    """
    if amount is None:
        return "0"
    
    s = f'{amount:f}'
    
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
        
    return s


def format_demurrage_rate(rate_val: str | int | float | Decimal | None, default: str = "1") -> str:
    """Форматирует ставку демерреджа из настроек БД ('1.0' -> '1', '0.1' -> '0.1', '2.50' -> '2.5')."""
    if rate_val is None:
        return default
    raw_str = str(rate_val).strip().replace(",", ".")
    if not raw_str:
        return default
    try:
        dec = Decimal(raw_str)
        return format_amount(dec)
    except (InvalidOperation, ValueError):
        return default


async def get_demurrage_rate_display() -> str:
    """Получает текущий процент демерреджа из настроек БД и форматирует его для справки."""
    try:
        raw_rate = await db.get_setting("demurrage_rate", "1.0")
    except Exception as e:
        logger.warning(f"Failed to read demurrage_rate setting for help text: {e}")
        return "1"
    return format_demurrage_rate(raw_rate, default="1")


async def format_help_text(template_str: str, **extra_kwargs) -> str:
    """Подставляет currency_symbol, demurrage_rate и доп. переменные в текст справки."""
    demurrage_rate = await get_demurrage_rate_display()
    params = {
        "currency_symbol": CURRENCY_SYMBOL,
        "demurrage_rate": demurrage_rate,
        **extra_kwargs,
    }
    return template_str.format(**params)

def validate_amount(text: str, max_value: Decimal = Decimal('1000000')) -> Decimal:
    """
    Парсит и валидирует целочисленную сумму в орфах (1 Ӫ неделим).
    """
    try:
        amount = Decimal(str(text).strip().replace(',', '.'))
        if amount <= 0:
            raise ValueError("Amount must be positive")
        if amount != amount.to_integral_value():
            raise ValueError("Amount must be an integer (Orf is indivisible)")
        if amount > max_value:
            raise ValueError(f"Amount exceeds maximum {max_value}")
        return amount.to_integral_value()
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid amount format")

def format_transactions_history(transactions: list, user_db_id: int) -> str:
    """
    Форматирует список транзакций в текстовый отчет по категориям.
    Ежедневный демерредж схлопывается в одну итоговую сводную строку (сумма + число дней).
    """
    response_parts = []
    top_ups, incoming, outgoing, manual_rems = [], [], [], []
    demurrage_total = Decimal('0')
    demurrage_days_count = 0

    for tx in transactions:
        if tx['to_user_id'] == user_db_id:
            if tx['type'] in ('manual_add', 'welcome_bonus', 'top_up', 'tag_reward'):
                top_ups.append(tx)
            elif tx['type'] in ('transfer', 'fund_payment', 'purchase', 'event_fee'):
                incoming.append(tx)
        elif tx['from_user_id'] == user_db_id:
            if tx['type'] in ('transfer', 'event_fee', 'purchase'):
                outgoing.append(tx)
            elif tx['type'] == 'demurrage':
                demurrage_total += Decimal(str(tx['amount']))
                demurrage_days_count += 1
            elif tx['type'] == 'manual_rem':
                manual_rems.append(tx)

    import html
    def format_tx_line(tx, sign, prefix="", peer_name=""):
        date_str = tx['created_at'].strftime('%d.%m %H:%M')
        amount_str = format_amount(Decimal(str(tx['amount'])))
        safe_comment = html.escape(tx['comment']) if tx['comment'] else ""
        safe_peer = html.escape(peer_name) if peer_name else ""
        comment = f" ({safe_comment})" if safe_comment else ""
        return f"  {sign} {amount_str} {prefix}{safe_peer}{comment} - {date_str}\n"

    if top_ups:
        response_parts.append("\n\n💰 <b>Пополнения:</b>\n")
        for tx in top_ups:
            response_parts.append(format_tx_line(tx, "✅ +"))

    if incoming:
        response_parts.append("\n📥 <b>Входящие переводы и продажи:</b>\n")
        for tx in incoming:
            if tx.get('sender_username') == 'fund' or tx['type'] == 'fund_payment':
                peer = "Фонда"
            elif tx.get('sender_username') == 'treasury':
                peer = "Игровой казны"
            else:
                peer = f"@{tx['sender_username']}" if tx.get('sender_username') else "Пользователь"
            response_parts.append(format_tx_line(tx, "➕", prefix="от ", peer_name=peer))

    if outgoing:
        response_parts.append("\n📤 <b>Исходящие переводы и платежи:</b>\n")
        for tx in outgoing:
            if tx['type'] == 'event_fee':
                peer = "Мероприятие"
            elif tx.get('recipient_username') == 'fund':
                peer = "Фонд"
            elif tx.get('recipient_username') == 'treasury':
                peer = "Игровая казна"
            else:
                peer = f"@{tx['recipient_username']}" if tx.get('recipient_username') else "Пользователь"
            response_parts.append(format_tx_line(tx, "➖ -", peer_name=peer))

    if demurrage_days_count > 0 or manual_rems:
        response_parts.append("\n💸 <b>Системные списания:</b>\n")
        if demurrage_days_count > 0:
            response_parts.append(
                f"  📉 Демерредж за {demurrage_days_count} дн.: -{format_amount(demurrage_total)} {CURRENCY_SYMBOL}\n"
            )
        for tx in manual_rems:
            response_parts.append(format_tx_line(tx, "➖ -", peer_name="Техническое списание"))

    return "".join(response_parts)

async def get_user_balance(telegram_id: int) -> Decimal:
    """Получает баланс пользователя."""
    user = await db.get_user(telegram_id=telegram_id)
    return Decimal(str(user['balance'])) if user else Decimal('0')

async def get_transaction_count(telegram_id: int) -> int:
    """Получает количество транзакций пользователя."""
    user = await db.get_user(telegram_id=telegram_id)
    return user['transaction_count'] if user else 0

async def is_admin(telegram_id: int) -> bool:
    """Проверяет, является ли пользователь администратором."""
    user = await db.get_user(telegram_id=telegram_id)
    return bool(user['is_admin']) if user else False



async def ensure_user_exists(telegram_id: int, username: str | None, is_bot: bool = False) -> bool:
    """
    Проверяет существование пользователя и создает его, если он отсутствует.
    Также обновляет username, если он появился или изменился.
    Игнорирует ботов.
    """
    if is_bot:
        logger.info(f"Ignored attempt to register a bot with id {telegram_id}")
        return False

    user = await db.get_user(telegram_id=telegram_id)
    
    if not user:
        await db.create_user(telegram_id, username)
        logger.info(f"New user created: {username or telegram_id}")
        return True
    
    if username and (not user['username'] or user['username'] != username.lower()):
        await db.update_user_username(telegram_id, username)
        logger.info(f"Username for user {telegram_id} updated to {username.lower()}")

    return False

def normalize_schedule_overrides(schedule_overrides: list[dict] | None) -> dict[date, dict]:
    """Преобразует список разовых исключений расписания в словарь {original_date: override_dict}."""
    result: dict[date, dict] = {}
    if not schedule_overrides:
        return result
    for ov in schedule_overrides:
        if not isinstance(ov, dict):
            continue
        orig_d = ov.get("original_date")
        if isinstance(orig_d, datetime):
            orig_d = orig_d.date()
        elif isinstance(orig_d, str):
            try:
                orig_d = date.fromisoformat(orig_d)
            except ValueError:
                continue
        if not isinstance(orig_d, date):
            continue

        new_dt = ov.get("new_datetime")
        if isinstance(new_dt, str):
            try:
                new_dt = datetime.fromisoformat(new_dt)
            except ValueError:
                new_dt = None
        if isinstance(new_dt, datetime):
            new_dt = new_dt.replace(tzinfo=MOSCOW_TZ) if new_dt.tzinfo is None else new_dt.astimezone(MOSCOW_TZ)
        else:
            new_dt = None

        result[orig_d] = {
            "original_date": orig_d,
            "new_datetime": new_dt,
            "is_cancelled": bool(ov.get("is_cancelled")),
        }
    return result


def get_recurring_occurrence_entries(
    weekday_val: str | int | None,
    event_time: time | None,
    start_date: date,
    end_date_window: date,
    event_end_date: date | None = None,
    schedule_overrides: list[dict] | None = None,
) -> list[dict]:
    """
    Возвращает все вхождения регулярного события для базовых дат в [start_date..end_date_window],
    плюс любые перенесённые вхождения, чья новая дата попала в это окно.
    Каждый элемент: {original_date, base_dt, effective_dt, status ('normal'|'rescheduled'|'cancelled')}.
    """
    weekdays = parse_weekdays(weekday_val)
    if not weekdays or event_time is None:
        return []

    overrides_map = normalize_schedule_overrides(schedule_overrides)
    candidate_orig_dates: set[date] = set()

    cur_d = start_date
    while cur_d <= end_date_window:
        if cur_d.weekday() in weekdays and (event_end_date is None or cur_d <= event_end_date):
            candidate_orig_dates.add(cur_d)
        cur_d += timedelta(days=1)

    # Учитываем переносы из соседних недель, чья новая дата попала в окно [start_date..end_date_window]
    for orig_d, ov in overrides_map.items():
        if orig_d.weekday() not in weekdays:
            continue
        if event_end_date is not None and orig_d > event_end_date:
            continue
        new_dt = ov.get("new_datetime")
        if not ov.get("is_cancelled") and new_dt is not None:
            if start_date <= new_dt.date() <= end_date_window:
                candidate_orig_dates.add(orig_d)

    entries: list[dict] = []
    for orig_d in sorted(candidate_orig_dates):
        base_dt = datetime.combine(orig_d, event_time, tzinfo=MOSCOW_TZ)
        ov = overrides_map.get(orig_d)
        if ov and ov.get("is_cancelled"):
            entries.append({
                "original_date": orig_d,
                "base_dt": base_dt,
                "effective_dt": None,
                "status": "cancelled",
            })
        elif ov and ov.get("new_datetime") is not None:
            new_dt = ov["new_datetime"]
            status = "normal" if new_dt == base_dt else "rescheduled"
            entries.append({
                "original_date": orig_d,
                "base_dt": base_dt,
                "effective_dt": new_dt,
                "status": status,
            })
        else:
            entries.append({
                "original_date": orig_d,
                "base_dt": base_dt,
                "effective_dt": base_dt,
                "status": "normal",
            })

    entries.sort(key=lambda item: (item["effective_dt"] or item["base_dt"], item["original_date"]))
    return entries


def get_next_run_info(
    event_type: str,
    event_date: datetime | None,
    weekday_val: str | int | None,
    event_time: time | None,
    last_run: datetime | None = None,
    end_date: date | None = None,
    schedule_overrides: list[dict] | None = None,
    now: datetime | None = None,
) -> tuple[datetime | None, bool, date | None]:
    """
    Вычисляет ближайший запуск события с учётом разовых переносов/отмен.
    Возвращает кортеж: (next_run_dt, is_rescheduled, original_date).
    """
    if now is None:
        now = datetime.now(MOSCOW_TZ)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=MOSCOW_TZ)
    else:
        now = now.astimezone(MOSCOW_TZ)

    if event_type == 'single':
        if event_date:
            ev_dt = event_date.replace(tzinfo=MOSCOW_TZ) if event_date.tzinfo is None else event_date.astimezone(MOSCOW_TZ)
            if ev_dt >= now:
                return ev_dt, False, ev_dt.date()
        return None, False, None

    if event_type == 'recurring' and weekday_val is not None and event_time is not None:
        weekdays = parse_weekdays(weekday_val)
        if not weekdays:
            return None, False, None

        overrides_map = normalize_schedule_overrides(schedule_overrides)
        scan_start = now.date() - timedelta(days=14)
        scan_end = now.date() + timedelta(days=60)
        if end_date is not None and end_date < scan_end:
            scan_end = end_date

        candidate_orig_dates: set[date] = set()
        if scan_start <= scan_end:
            cur_d = scan_start
            while cur_d <= scan_end:
                if cur_d.weekday() in weekdays:
                    candidate_orig_dates.add(cur_d)
                cur_d += timedelta(days=1)

        for orig_d, ov in overrides_map.items():
            if orig_d.weekday() not in weekdays:
                continue
            if end_date is not None and orig_d > end_date:
                continue
            if not ov.get("is_cancelled") and ov.get("new_datetime") is not None and ov["new_datetime"] >= now:
                candidate_orig_dates.add(orig_d)

        best: tuple[datetime, bool, date] | None = None
        for orig_d in candidate_orig_dates:
            base_dt = datetime.combine(orig_d, event_time, tzinfo=MOSCOW_TZ)
            ov = overrides_map.get(orig_d)
            if ov and ov.get("is_cancelled"):
                continue
            if ov and ov.get("new_datetime") is not None:
                eff_dt = ov["new_datetime"]
                is_resched = (eff_dt != base_dt)
            else:
                eff_dt = base_dt
                is_resched = False

            if eff_dt < now:
                continue
            if best is None or eff_dt < best[0]:
                best = (eff_dt, is_resched, orig_d)

        if best is not None:
            return best

    return None, False, None


def get_next_run_time(
    event_type: str,
    event_date: datetime | None,
    weekday_val: str | int | None,
    event_time: time | None,
    last_run: datetime | None = None,
    end_date: date | None = None,
    schedule_overrides: list[dict] | None = None,
    now: datetime | None = None,
) -> datetime | None:
    """
    Вычисляет следующую дату и время для события на основе его типа, расписания
    и разовых переносов/отмен конкретных дат.
    Всегда возвращает aware datetime в Europe/Moscow.
    Поддерживает мульти-дни недели для recurring (например '0,2,4').
    """
    next_dt, _, _ = get_next_run_info(
        event_type=event_type,
        event_date=event_date,
        weekday_val=weekday_val,
        event_time=event_time,
        last_run=last_run,
        end_date=end_date,
        schedule_overrides=schedule_overrides,
        now=now,
    )
    return next_dt


def parse_reschedule_time(raw_text: str) -> time:
    """Парсит время ЧЧ:ММ (поддерживает 9:30 и 09:30). Бросает ValueError при ошибке."""
    cleaned = (raw_text or "").strip().replace(".", ":")
    parts = cleaned.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError("Invalid time format")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("Time out of range")
    return time(hh, mm)


def parse_reschedule_datetime(raw_text: str, reference_date: date) -> datetime:
    """
    Парсит дату и время для разового переноса события в Europe/Moscow.
    Поддерживает форматы:
      - 'ДД.ММ.ГГГГ ЧЧ:ММ' (например '25.12.2026 18:30')
      - 'ДД.ММ ЧЧ:ММ' (например '25.12 18:30', год подбирается автоматически, включая переход через Новый год)
    """
    cleaned = " ".join((raw_text or "").strip().split())
    parts = cleaned.split(" ")
    if len(parts) != 2:
        raise ValueError("Expected date and time")
    date_part, time_part = parts[0].replace(",", ".").replace("/", "."), parts[1]
    parsed_time = parse_reschedule_time(time_part)

    date_pieces = date_part.split(".")
    if len(date_pieces) == 3:
        if not all(p.isdigit() for p in date_pieces):
            raise ValueError("Invalid full date")
        dd, mm, yyyy = int(date_pieces[0]), int(date_pieces[1]), int(date_pieces[2])
        if yyyy < 100:
            yyyy += 2000
        target_d = date(yyyy, mm, dd)
    elif len(date_pieces) == 2:
        if not all(p.isdigit() for p in date_pieces):
            raise ValueError("Invalid short date")
        dd, mm = int(date_pieces[0]), int(date_pieces[1])
        candidates = []
        for yr in (reference_date.year - 1, reference_date.year, reference_date.year + 1):
            try:
                candidates.append(date(yr, mm, dd))
            except ValueError:
                continue
        if not candidates:
            raise ValueError("Invalid calendar date")
        target_d = min(candidates, key=lambda d: abs((d - reference_date).days))
    else:
        raise ValueError("Invalid date format")

    return datetime.combine(target_d, parsed_time, tzinfo=MOSCOW_TZ)

def add_message_ids_to_state(data: dict, *msg_ids: int) -> list:
    """Helper for limiting message_ids in state to prevent memory leak."""
    MAX_IDS = 15
    msgs = data.get('message_ids', [])
    msgs = list(msgs)
    for mid in msg_ids:
        msgs.append(mid)
    return msgs[-MAX_IDS:]

def add_message_id_to_state(data: dict, msg_id: int) -> list:
    return add_message_ids_to_state(data, msg_id)

async def check_is_group_member(bot: Bot, user_id: int) -> bool:
    """Проверяет, является ли пользователь участником основной группы."""
    try:
        member = await bot.get_chat_member(chat_id=MAIN_GROUP_ID, user_id=user_id)
        return member.status in ('member', 'administrator', 'creator', 'restricted')
    except Exception as e:
        logger.debug(f"Failed to check group membership: {e}")
        return False


def safe_format_template(template_str: str, **kwargs) -> str:
    """Безопасная подстановка плейсхолдеров без риска KeyError/ValueError на пользовательском вводе."""
    if not template_str:
        return ""
    result = template_str
    import html as html_module
    for key, val in kwargs.items():
        val_str = str(val) if val is not None else ""
        # Не экранируем уже готовые безопасные сущности Telegram и сырой HTML
        if key not in ("mention", "username", "bot_username", "link", "currency_symbol") and not key.startswith("raw_"):
            val_str = html_module.escape(val_str)
        result = result.replace(f"{{{key}}}", val_str)
    return result

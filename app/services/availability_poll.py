# app/services/availability_poll.py
"""Движок опросов доступного времени: часовые пояса, 2-часовые слоты и тепловая карта по MSK."""
from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Optional, Sequence, Tuple

MSK_OFFSET_HOURS = 3

# 9 двухчасовых слотов с 06:00 до 00:00 по локальному времени участника
SLOT_HOURS: Tuple[int, ...] = (6, 8, 10, 12, 14, 16, 18, 20, 22)
ALL_SLOTS_MASK = (1 << len(SLOT_HOURS)) - 1  # 0b111111111 = 511

VALID_SCOPES = ("weekend", "weekday", "both")

# Популярные часовые пояса (смещение от UTC в часах)
COMMON_UTC_OFFSETS: Tuple[Tuple[int, str], ...] = (
    (-8, "UTC−8"),
    (-7, "UTC−7"),
    (-6, "UTC−6"),
    (-5, "UTC−5"),
    (-4, "UTC−4"),
    (-3, "UTC−3"),
    (0, "UTC+0"),
    (1, "UTC+1"),
    (2, "UTC+2"),
    (3, "МСК"),
    (4, "UTC+4"),
    (5, "UTC+5"),
    (6, "UTC+6"),
    (7, "UTC+7"),
    (8, "UTC+8"),
    (9, "UTC+9"),
    (10, "UTC+10"),
)

# Целевые группы дней для пересчёта и тепловой карты
DAY_LABELS = {
    "wd": "Будни (Пн–Пт)",
    "sat": "Суббота",
    "sun": "Воскресенье",
}
DAY_SHORT = {
    "wd": "Пн–Пт",
    "sat": "Сб",
    "sun": "Вс",
}


def normalize_scope(scope: Optional[str]) -> str:
    return scope if scope in VALID_SCOPES else "weekend"


def scope_label(scope: Optional[str]) -> str:
    s = normalize_scope(scope)
    if s == "weekday":
        return "Будни (Пн–Пт)"
    if s == "both":
        return "Будни и Выходные"
    return "Выходные (Сб / Вс)"


def next_scope(scope: Optional[str]) -> str:
    s = normalize_scope(scope)
    if s == "weekend":
        return "both"
    if s == "both":
        return "weekday"
    return "weekend"


def format_utc_offset(offset_hours: int) -> str:
    oh = int(offset_hours)
    if oh == MSK_OFFSET_HOURS:
        return "МСК (UTC+3)"
    if oh == 0:
        return "UTC+0"
    if oh > 0:
        return f"UTC+{oh}"
    return f"UTC−{abs(oh)}"


def format_local_hour_for_offset(offset_hours: int, now_utc: Optional[datetime] = None) -> str:
    """Возвращает текущее локальное время HH:MM для указанного смещения UTC."""
    ref = now_utc or datetime.now(timezone.utc)
    local_h = (ref.hour + int(offset_hours)) % 24
    return f"{local_h:02d}:{ref.minute:02d}"


def slot_label(slot_idx: int) -> str:
    start = SLOT_HOURS[int(slot_idx)]
    end = (start + 2) % 24
    end_str = "24" if end == 0 else f"{end:02d}"
    return f"{start:02d}–{end_str}"


def toggle_slot_bit(mask: int, slot_idx: int) -> int:
    return int(mask) ^ (1 << int(slot_idx))


def toggle_weekend_both(sat_mask: int, sun_mask: int, slot_idx: int) -> Tuple[int, int]:
    """Если оба дня включены на этом слоте — выключает оба; иначе включает оба."""
    bit = 1 << int(slot_idx)
    if (sat_mask & bit) and (sun_mask & bit):
        return sat_mask & ~bit, sun_mask & ~bit
    return sat_mask | bit, sun_mask | bit


def count_selected_slots(sat_mask: int = 0, sun_mask: int = 0, wd_mask: int = 0, scope: str = "weekend") -> int:
    s = normalize_scope(scope)
    total = 0
    if s in ("weekend", "both"):
        total += bin(int(sat_mask) & ALL_SLOTS_MASK).count("1")
        total += bin(int(sun_mask) & ALL_SLOTS_MASK).count("1")
    if s in ("weekday", "both"):
        total += bin(int(wd_mask) & ALL_SLOTS_MASK).count("1")
    return total


def _shift_day(day_key: str, day_shift: int) -> str:
    """Переносит день при пересечении полуночи при пересчёте в MSK."""
    if day_shift == 0:
        return day_key
    if day_key == "sat":
        return "sun" if day_shift > 0 else "wd"
    if day_key == "sun":
        return "wd" if day_shift > 0 else "sat"
    return "wd"


def expand_response_to_msk_hours(
    utc_offset_hours: int,
    sat_mask: int = 0,
    sun_mask: int = 0,
    wd_mask: int = 0,
    scope: str = "weekend",
) -> Dict[str, set]:
    """Переводит выбранные локальные 2-часовые слоты участника в 1-часовые бакеты MSK."""
    s = normalize_scope(scope)
    delta = MSK_OFFSET_HOURS - int(utc_offset_hours)
    result: Dict[str, set] = {"wd": set(), "sat": set(), "sun": set()}

    def apply_mask(day_key: str, mask: int) -> None:
        m = int(mask) & ALL_SLOTS_MASK
        for idx, start_h in enumerate(SLOT_HOURS):
            if not (m & (1 << idx)):
                continue
            for local_h in (start_h, start_h + 1):
                shifted = local_h + delta
                day_shift = shifted // 24
                msk_h = shifted % 24
                target_day = _shift_day(day_key, day_shift)
                result[target_day].add(msk_h)

    if s in ("weekend", "both"):
        apply_mask("sat", sat_mask)
        apply_mask("sun", sun_mask)
    if s in ("weekday", "both"):
        apply_mask("wd", wd_mask)
    return result


def compute_availability_heatmap(
    responses: Sequence[Dict[str, Any]],
    scope: str = "weekend",
) -> Dict[str, Any]:
    """
    Строит тепловую карту доступности по Москве (MSK) и находит топ-3 лучших 2-часовых окон.
    Корректно учитывает нечётные смещения часовых поясов (пересчёт через 1-часовые бакеты).
    """
    s = normalize_scope(scope)
    day_order = ["sat", "sun"] if s == "weekend" else (["wd"] if s == "weekday" else ["sat", "sun", "wd"])

    hourly: Dict[str, List[set]] = {d: [set() for _ in range(24)] for d in ("wd", "sat", "sun")}
    total_voters = 0

    for idx, resp in enumerate(responses):
        uid = resp.get("voter_telegram_id", idx)
        total_voters += 1
        expanded = expand_response_to_msk_hours(
            utc_offset_hours=int(resp.get("utc_offset_hours", MSK_OFFSET_HOURS)),
            sat_mask=int(resp.get("sat_mask") or 0),
            sun_mask=int(resp.get("sun_mask") or 0),
            wd_mask=int(resp.get("wd_mask") or 0),
            scope=s,
        )
        for d in ("wd", "sat", "sun"):
            for h in expanded[d]:
                hourly[d][h].add(uid)

    # Двухчасовые окна на фиксированной сетке 00–02, 02–04, ..., 22–24 для наглядной карты
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    top_windows: List[Dict[str, Any]] = []

    for d in day_order:
        day_buckets: List[Dict[str, Any]] = []
        for start_h in range(0, 24, 2):
            u0 = hourly[d][start_h]
            u1 = hourly[d][start_h + 1]
            # Полное совпадение — свободен оба часа; если нечётный пояс — учитываем в пересечении / максимуме
            full_cnt = len(u0 & u1)
            any_cnt = len(u0 | u1)
            end_str = "24" if start_h + 2 == 24 else f"{start_h + 2:02d}"
            day_buckets.append({
                "start_h": start_h,
                "label": f"{start_h:02d}–{end_str}",
                "count": full_cnt,
                "any_count": any_cnt,
            })
        buckets[d] = day_buckets

        # Для топ-окон проверяем старт с любого часа (0..23), чтобы точно ловить окна типа 17–19 MSK
        for start_h in range(24):
            next_h = (start_h + 1) % 24
            if start_h == 23:
                continue  # не пересекаем полночь в топ-окнах
            both_cnt = len(hourly[d][start_h] & hourly[d][next_h])
            if both_cnt <= 0:
                continue
            top_windows.append({
                "day": d,
                "start_h": start_h,
                "label": f"{DAY_SHORT[d]} {start_h:02d}:00–{start_h + 2:02d}:00 MSK",
                "count": both_cnt,
            })

    # Сортируем топ-окна и оставляем не более 3 непересекающихся (или сдвинутых минимум на 2 часа)
    top_windows.sort(key=lambda w: (-w["count"], day_order.index(w["day"]), w["start_h"]))
    picked_top: List[Dict[str, Any]] = []
    for cand in top_windows:
        overlaps = any(
            p["day"] == cand["day"] and abs(p["start_h"] - cand["start_h"]) < 2
            for p in picked_top
        )
        if not overlaps:
            picked_top.append(cand)
        if len(picked_top) >= 3:
            break

    return {
        "scope": s,
        "day_order": day_order,
        "total_voters": total_voters,
        "buckets": buckets,
        "top_windows": picked_top,
    }


def _heat_bar(count: int, max_count: int) -> str:
    if max_count <= 0 or count <= 0:
        return "····"
    ratio = count / max_count
    if ratio >= 0.85:
        return "████"
    if ratio >= 0.60:
        return "▓▓▓░"
    if ratio >= 0.35:
        return "▒▒░░"
    return "░░░░"


def format_availability_results_html(
    title: str,
    heatmap: Dict[str, Any],
    *,
    is_closed: bool = False,
    is_anonymous: bool = True,
    description: Optional[str] = None,
) -> str:
    """Форматирует наглядную тепловую карту доступности по Москве (MSK)."""
    status_line = "🏁 <b>Итоги опроса времени</b>" if is_closed else "📊 <b>Тепловая карта времени (MSK)</b>"
    anon_label = "анонимный" if is_anonymous else "открытый"
    total = int(heatmap.get("total_voters") or 0)

    lines = [status_line, f"<b>{escape(title)}</b>"]
    if description:
        lines.append(f"<i>{escape(description)}</i>")
    lines.append(f"Ответило: <b>{total}</b> чел. · {anon_label} · {scope_label(heatmap.get('scope'))}")

    if total == 0:
        lines.append("")
        lines.append("<i>Пока никто не отметил удобное время.</i>")
        return "\n".join(lines)

    top_windows = heatmap.get("top_windows") or []
    if top_windows:
        lines.append("")
        lines.append("<b>Лучшие 2-часовые окна:</b>")
        medals = ("🥇", "🥈", "🥉")
        for idx, w in enumerate(top_windows):
            icon = medals[idx] if idx < len(medals) else "•"
            lines.append(f"{icon} {escape(w['label'])} — <b>{w['count']}/{total}</b> чел.")

    max_full = 0
    max_any = 0
    for d in heatmap.get("day_order") or []:
        for b in heatmap["buckets"][d]:
            max_full = max(max_full, b["count"])
            max_any = max(max_any, b["any_count"])
    max_count = max_full if max_full > 0 else max_any

    for d in heatmap.get("day_order") or []:
        day_rows = [b for b in heatmap["buckets"][d] if b["any_count"] > 0]
        if not day_rows:
            continue
        lines.append("")
        lines.append(f"<b>{DAY_LABELS[d]} (MSK):</b>")
        pre_lines = []
        for b in day_rows:
            cnt = b["count"]
            display_cnt = cnt if cnt > 0 else b["any_count"]
            bar = _heat_bar(display_cnt, max_count)
            peak_mark = " ★" if (max_full > 0 and cnt == max_full) else ""
            if cnt == 0 and b["any_count"] > 0:
                pre_lines.append(f"{b['label']}  {bar}  ~{b['any_count']}/{total}")
            else:
                pre_lines.append(f"{b['label']}  {bar}  {cnt}/{total}{peak_mark}")
        lines.append(f"<pre>{escape(chr(10).join(pre_lines))}</pre>")

    return "\n".join(lines)

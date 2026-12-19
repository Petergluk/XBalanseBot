# app/services/majority_judgment.py
"""Чистый модуль расчёта результатов голосования по методу Majority Judgment
(«голосование большинством», Балински и Лараки).

Не зависит от Telegram / БД — легко тестируется отдельно.
"""
from dataclasses import dataclass
from html import escape
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

GRADE_MIN = 1
GRADE_MAX = 5

GRADES_META: Dict[int, Tuple[str, str]] = {
    5: ("😍", "Отлично"),
    4: ("😊", "Хорошо"),
    3: ("😐", "Средне"),
    2: ("😕", "Слабо"),
    1: ("👎", "Плохо"),
}

ORDERED_GRADES: Tuple[int, ...] = (5, 4, 3, 2, 1)


def grade_emoji(grade: int) -> str:
    return GRADES_META.get(grade, ("•", str(grade)))[0]


def grade_label(grade: int) -> str:
    return GRADES_META.get(grade, ("•", str(grade)))[1]


def grade_badge(grade: Optional[int]) -> str:
    if grade is None:
        return "— нет оценок"
    emoji, label = GRADES_META.get(grade, ("•", str(grade)))
    return f"{emoji} {label} ({grade})"


def lower_median(sorted_grades: Sequence[int]) -> Optional[int]:
    """Нижняя медиана по Балински–Лараки для отсортированного по возрастанию списка."""
    n = len(sorted_grades)
    if n == 0:
        return None
    return sorted_grades[(n - 1) // 2]


def majority_profile(grades: Iterable[int]) -> Tuple[int, ...]:
    """Строит полный профиль Majority Judgment для разрешения ничьих.

    Итеративно берётся нижняя медиана и удаляется один её экземпляр.
    Лексикографическое сравнение кортежей по убыванию точно реализует
    классическое правило тай-брейка Балински–Лараки (с учётом всех голосов).
    """
    arr = sorted(g for g in grades if GRADE_MIN <= g <= GRADE_MAX)
    profile: List[int] = []
    while arr:
        idx = (len(arr) - 1) // 2
        profile.append(arr.pop(idx))
    return tuple(profile)


@dataclass(frozen=True)
class OptionResult:
    option_id: int
    label: str
    position: int
    rank: int
    votes_count: int
    median_grade: Optional[int]
    profile: Tuple[int, ...]
    counts: Dict[int, int]  # {5: n5, 4: n4, 3: n3, 2: n2, 1: n1}
    above_count: int
    below_count: int
    above_pct: int
    below_pct: int
    gauge_sign: str  # '+', '-', или '' (при равенстве или 0 голосах)


def compute_majority_judgment(
    options: Sequence[Dict],
    votes_by_option: Dict[int, Sequence[int]],
) -> List[OptionResult]:
    """Вычисляет рейтинг вариантов по методу Majority Judgment.

    options: последовательность словарей с ключами `id`, `label`, `position`.
    votes_by_option: словарь `{option_id: [grade, ...]}`.
    """
    raw_items: List[Tuple[Dict, Tuple[int, ...], Dict[int, int], int, int, int, int, int, str]] = []

    for opt in options:
        opt_id = int(opt["id"])
        valid_grades = [
            int(g) for g in votes_by_option.get(opt_id, ())
            if isinstance(g, int) and GRADE_MIN <= g <= GRADE_MAX
        ]
        n = len(valid_grades)
        counts = {g: 0 for g in ORDERED_GRADES}
        for g in valid_grades:
            counts[g] += 1

        prof = majority_profile(valid_grades)
        med = prof[0] if prof else None

        if med is not None and n > 0:
            above = sum(counts[g] for g in ORDERED_GRADES if g > med)
            below = sum(counts[g] for g in ORDERED_GRADES if g < med)
            above_pct = round(above * 100 / n)
            below_pct = round(below * 100 / n)
            gauge_sign = "+" if above > below else ("-" if below > above else "")
        else:
            above = below = above_pct = below_pct = 0
            gauge_sign = ""

        raw_items.append((opt, prof, counts, n, above, below, above_pct, below_pct, gauge_sign))

    # Сортировка:
    # 1) сначала варианты с голосами (has_votes=1), потом без голосов (0);
    # 2) затем лексикографически по убыванию majority_profile;
    # 3) затем по исходной позиции для стабильного порядка при полной ничьей.
    raw_items.sort(
        key=lambda item: (
            0 if item[3] > 0 else 1,
            tuple(-g for g in item[1]),
            int(item[0].get("position", 0)),
            int(item[0]["id"]),
        )
    )

    results: List[OptionResult] = []
    prev_key: Optional[Tuple[int, Tuple[int, ...]]] = None
    current_rank = 0

    for idx, (opt, prof, counts, n, above, below, above_pct, below_pct, gauge_sign) in enumerate(raw_items, start=1):
        rank_key = (0 if n > 0 else 1, prof)
        if rank_key != prev_key:
            current_rank = idx
            prev_key = rank_key

        results.append(
            OptionResult(
                option_id=int(opt["id"]),
                label=str(opt["label"]),
                position=int(opt.get("position", 0)),
                rank=current_rank,
                votes_count=n,
                median_grade=prof[0] if prof else None,
                profile=prof,
                counts=counts,
                above_count=above,
                below_count=below,
                above_pct=above_pct,
                below_pct=below_pct,
                gauge_sign=gauge_sign,
            )
        )

    return results


def _rank_badge(rank: int, has_votes: bool) -> str:
    if not has_votes:
        return "⚪"
    if rank == 1:
        return "🥇"
    if rank == 2:
        return "🥈"
    if rank == 3:
        return "🥉"
    return f"{rank}."


def _build_bar(above_pct: int, below_pct: int, width: int = 8) -> str:
    """Компактная полоска распределения: 🟩 выше · 🟨 медиана · 🟥 ниже."""
    above_blocks = round(above_pct * width / 100)
    below_blocks = round(below_pct * width / 100)
    if above_blocks + below_blocks > width:
        if above_blocks >= below_blocks:
            above_blocks = max(0, width - below_blocks)
        else:
            below_blocks = max(0, width - above_blocks)
    med_blocks = max(0, width - above_blocks - below_blocks)
    return "🟩" * above_blocks + "🟨" * med_blocks + "🟥" * below_blocks


def format_results_html(
    title: str,
    results: Sequence[OptionResult],
    total_voters: int,
    is_closed: bool = False,
    is_anonymous: bool = True,
    description: Optional[str] = None,
    show_bars: bool = True,
    max_len: int = 3900,
) -> str:
    """Форматирует итоги Majority Judgment в безопасный HTML для Telegram."""
    status_line = "🏁 <b>Итоги голосования (Majority Judgment)</b>" if is_closed else "📊 <b>Промежуточные итоги (Majority Judgment)</b>"
    anon_label = "анонимное" if is_anonymous else "открытое"

    lines: List[str] = [
        status_line,
        f"<b>{escape(title)}</b>",
    ]
    if description:
        lines.append(f"<i>{escape(description)}</i>")
    lines.append(f"Проголосовало: <b>{total_voters}</b> чел. · {anon_label}")
    lines.append("")

    if total_voters == 0:
        lines.append("Пока нет ни одного голоса.")
        return "\n".join(lines)

    for res in results:
        badge = _rank_badge(res.rank, res.votes_count > 0)
        if res.median_grade is not None:
            m_emoji, m_label = GRADES_META[res.median_grade]
            sign = res.gauge_sign
            head = f"{badge} <b>{escape(res.label)}</b> — {m_emoji} {m_label}{sign} (мед. {res.median_grade})"
            dist = " · ".join(f"{GRADE_MAX - i}:{res.counts[GRADE_MAX - i]}" for i in range(5))
            meta_parts = [f"оценок: {res.votes_count}", f"выше {res.above_pct}% / ниже {res.below_pct}%"]
            block = [head]
            if show_bars:
                block.append(f"   {_build_bar(res.above_pct, res.below_pct)}  <code>{dist}</code>")
            block.append(f"   <i>{' · '.join(meta_parts)}</i>")
        else:
            block = [f"{badge} <b>{escape(res.label)}</b> — нет оценок"]

        candidate = "\n".join(lines + block)
        if len(candidate) > max_len:
            lines.append("… (часть вариантов скрыта из-за лимита длины сообщения)")
            break
        lines.extend(block)

    lines.append("")
    lines.append("<i>Как считается: побеждает вариант с лучшей медианой оценок; при равенстве поочерёдно отбрасывается медиана каждого варианта (правило Majority Judgment).</i>")
    return "\n".join(lines)

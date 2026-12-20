# app/services/schulze.py
"""Чистый модуль расчёта результатов преференциального голосования по методу Шульца
(Schulze / Condorcet widest-path method).

Не зависит от Telegram / БД — легко тестируется отдельно.
"""
from dataclasses import dataclass
from html import escape
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class SchulzeOptionResult:
    option_id: int
    label: str
    position: int
    rank: int
    schulze_wins: int
    pairwise_wins: int
    pairwise_losses: int
    total_opponents: int
    first_choice_count: int
    ranked_count: int


@dataclass(frozen=True)
class SchulzeOutcome:
    results: List[SchulzeOptionResult]
    pairwise: Dict[Tuple[int, int], int]  # d[i, j]: сколько избирателей поставили i строго выше j
    strongest: Dict[Tuple[int, int], int]  # p[i, j]: сильнейший путь от i к j
    total_voters: int


def compute_schulze(
    options: Sequence[Dict],
    ballots: Sequence[Dict[int, int]],
) -> SchulzeOutcome:
    """Вычисляет рейтинг вариантов по методу Шульца.

    options: последовательность словарей с ключами `id`, `label`, `position`.
    ballots: список бюллетеней избирателей `{option_id: rank_pos}`, где меньший
             `rank_pos` означает более высокое предпочтение (1 — лучший).
             Неуказанные в бюллетене варианты считаются равными между собой и
             находятся строго ниже всех указанных.
    """
    opt_ids = [int(o["id"]) for o in options]
    opt_set = set(opt_ids)
    n = len(opt_ids)

    # Очищаем бюллетени (только существующие опции и положительные ранги)
    clean_ballots: List[Dict[int, int]] = []
    for b in ballots:
        cb = {int(k): int(v) for k, v in b.items() if int(k) in opt_set and int(v) >= 1}
        if cb:
            clean_ballots.append(cb)

    total_voters = len(clean_ballots)
    pairwise: Dict[Tuple[int, int], int] = {(i, j): 0 for i in opt_ids for j in opt_ids if i != j}
    first_choice: Dict[int, int] = {i: 0 for i in opt_ids}
    ranked_count: Dict[int, int] = {i: 0 for i in opt_ids}

    for b in clean_ballots:
        min_rank = min(b.values())
        for oid, r in b.items():
            ranked_count[oid] += 1
            if r == min_rank:
                first_choice[oid] += 1

        for i in opt_ids:
            ri = b.get(i)
            for j in opt_ids:
                if i == j:
                    continue
                rj = b.get(j)
                if ri is not None and rj is not None:
                    if ri < rj:
                        pairwise[(i, j)] += 1
                elif ri is not None and rj is None:
                    pairwise[(i, j)] += 1

    # Сильнейшие пути (алгоритм Флойда–Уоршелла для метода Шульца)
    strongest: Dict[Tuple[int, int], int] = {(i, j): 0 for i in opt_ids for j in opt_ids if i != j}
    for i in opt_ids:
        for j in opt_ids:
            if i != j and pairwise[(i, j)] > pairwise[(j, i)]:
                strongest[(i, j)] = pairwise[(i, j)]

    for i in opt_ids:
        for j in opt_ids:
            if i == j:
                continue
            for k in opt_ids:
                if k == i or k == j:
                    continue
                cand = min(strongest[(j, i)], strongest[(i, k)])
                if cand > strongest[(j, k)]:
                    strongest[(j, k)] = cand

    schulze_wins: Dict[int, int] = {i: 0 for i in opt_ids}
    pw_wins: Dict[int, int] = {i: 0 for i in opt_ids}
    pw_losses: Dict[int, int] = {i: 0 for i in opt_ids}

    for i in opt_ids:
        for j in opt_ids:
            if i == j:
                continue
            if strongest[(i, j)] > strongest[(j, i)]:
                schulze_wins[i] += 1
            if pairwise[(i, j)] > pairwise[(j, i)]:
                pw_wins[i] += 1
            elif pairwise[(i, j)] < pairwise[(j, i)]:
                pw_losses[i] += 1

    # Сортируем по числу побед по Шульцу, затем по чистым парным победам,
    # затем по количеству 1-х мест, затем по исходной позиции.
    # Истинный ранг (одинаковое место при полной ничьей) определяется по
    # (schulze_wins, есть ли голоса вообще).
    ordered_opts = sorted(
        options,
        key=lambda o: (
            0 if total_voters > 0 and ranked_count[int(o["id"])] > 0 else 1,
            -schulze_wins[int(o["id"])],
            -(pw_wins[int(o["id"])] - pw_losses[int(o["id"])]),
            -first_choice[int(o["id"])],
            int(o.get("position", 0)),
            int(o["id"]),
        ),
    )

    results: List[SchulzeOptionResult] = []
    prev_key: Optional[Tuple[int, int]] = None
    current_rank = 0
    for idx, o in enumerate(ordered_opts, start=1):
        oid = int(o["id"])
        has_rank = 0 if (total_voters > 0 and ranked_count[oid] > 0) else 1
        key = (has_rank, schulze_wins[oid])
        if key != prev_key:
            current_rank = idx
            prev_key = key

        results.append(
            SchulzeOptionResult(
                option_id=oid,
                label=str(o["label"]),
                position=int(o.get("position", 0)),
                rank=current_rank,
                schulze_wins=schulze_wins[oid],
                pairwise_wins=pw_wins[oid],
                pairwise_losses=pw_losses[oid],
                total_opponents=max(0, n - 1),
                first_choice_count=first_choice[oid],
                ranked_count=ranked_count[oid],
            )
        )

    return SchulzeOutcome(
        results=results,
        pairwise=pairwise,
        strongest=strongest,
        total_voters=total_voters,
    )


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


def _format_pairwise_matrix(outcome: SchulzeOutcome) -> Optional[str]:
    """Компактная парная матрица Шульца (для 2..6 вариантов)."""
    res = outcome.results
    m = len(res)
    if m < 2 or m > 6 or outcome.total_voters == 0:
        return None
    col_w = 3
    header = "   " + " ".join(f"{i + 1:>{col_w}}" for i in range(m))
    rows = [header]
    for i, ri in enumerate(res):
        cells = []
        for j, rj in enumerate(res):
            if i == j:
                cells.append(f"{'·':>{col_w}}")
            else:
                val = outcome.pairwise[(ri.option_id, rj.option_id)]
                cells.append(f"{val:>{col_w}}")
        rows.append(f"{i + 1:<2} " + " ".join(cells))
    return "\n".join(rows)


def format_schulze_results_html(
    title: str,
    outcome: SchulzeOutcome,
    is_closed: bool = False,
    is_anonymous: bool = True,
    description: Optional[str] = None,
    max_len: int = 3900,
) -> str:
    """Форматирует итоги голосования по методу Шульца в безопасный HTML для Telegram."""
    status_line = (
        "🏁 <b>Итоги голосования (Метод Шульца)</b>"
        if is_closed
        else "📊 <b>Промежуточные итоги (Метод Шульца)</b>"
    )
    anon_label = "анонимное" if is_anonymous else "открытое"

    lines: List[str] = [
        status_line,
        f"<b>{escape(title)}</b>",
    ]
    if description:
        lines.append(f"<i>{escape(description)}</i>")
    lines.append(f"Проголосовало: <b>{outcome.total_voters}</b> чел. · {anon_label}")
    lines.append("")

    if outcome.total_voters == 0:
        lines.append("Пока нет ни одного голоса.")
        return "\n".join(lines)

    for idx, res in enumerate(outcome.results, start=1):
        badge = _rank_badge(res.rank, res.ranked_count > 0)
        head = f"{badge} <b>{escape(res.label)}</b>"
        meta = (
            f"   <i>побед по Шульцу: {res.schulze_wins}/{res.total_opponents}"
            f" · 1-х мест: {res.first_choice_count}"
            f" · парные: {res.pairwise_wins}–{res.pairwise_losses}</i>"
        )
        candidate = "\n".join(lines + [head, meta])
        if len(candidate) > max_len - 250:
            lines.append("… (часть вариантов скрыта из-за лимита длины сообщения)")
            break
        lines.append(head)
        lines.append(meta)

    matrix = _format_pairwise_matrix(outcome)
    if matrix:
        block = f"\n<b>Матрица попарных предпочтений</b> (строка выше столбца):\n<pre>{escape(matrix)}</pre>"
        if len("\n".join(lines)) + len(block) <= max_len:
            lines.append(block)

    lines.append("")
    lines.append(
        "<i>Как считается: сравнивается каждая пара вариантов (кто стоял выше в бюллетенях), "
        "затем строятся сильнейшие пути по алгоритму Шульца.</i>"
    )
    return "\n".join(lines)

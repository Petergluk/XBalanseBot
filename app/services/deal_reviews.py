# app/services/deal_reviews.py
"""Чистая логика подбора правила хэштега, валидации и форматирования отзывов по сделкам."""
import html
from typing import Any, Dict, Iterable, Optional, Tuple

FEEDBACK_HASHTAG_PRIORITY = (
    "feedback",
    "фидбэк",
    "фидбек",
    "отзыв",
    "отзывы",
    "review",
)

MAX_REVIEW_CHARS = 2000


def normalize_hashtag(tag: str) -> str:
    """Нормализует хэштег: убирает ведущие # и пробелы, приводит к нижнему регистру."""
    return (tag or "").strip().lstrip("#").strip().lower()


def pick_feedback_rule(rules: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Выбирает активное правило поощрения для отзывов из списка правил tag_rules.
    Приоритет: feedback -> фидбэк -> фидбек -> отзыв -> отзывы -> review.
    """
    active = [r for r in rules if r and r.get("is_active", True) and r.get("hashtag")]
    if not active:
        return None
    by_tag: Dict[str, Dict[str, Any]] = {}
    for rule in active:
        norm = normalize_hashtag(str(rule.get("hashtag", "")))
        if norm and norm not in by_tag:
            by_tag[norm] = rule
    for candidate in FEEDBACK_HASHTAG_PRIORITY:
        if candidate in by_tag:
            return by_tag[candidate]
    return None


def validate_review_text(
    raw_text: Optional[str],
    min_chars: int = 0,
    max_chars: int = MAX_REVIEW_CHARS,
) -> Tuple[str, Optional[str]]:
    """
    Проверяет текст отзыва.
    Возвращает (очищенный_текст, код_ошибки_или_None).
    Коды ошибок: 'empty', 'too_short', 'too_long'.
    """
    text = (raw_text or "").strip()
    if not text:
        return "", "empty"
    if min_chars > 0 and len(text) < min_chars:
        return text, "too_short"
    if len(text) > max_chars:
        return text, "too_long"
    return text, None


def format_buyer_label(
    username: Optional[str],
    full_name: Optional[str],
    telegram_id: int,
) -> str:
    """Форматирует безопасную HTML-метку покупателя для поста в группе."""
    if username:
        return f"@{html.escape(username.lstrip('@'))}"
    display = html.escape((full_name or "Участник").strip() or "Участник")
    return f'<a href="tg://user?id={int(telegram_id)}">{display}</a>'


def format_seller_label(username: Optional[str], telegram_id: Optional[int] = None) -> str:
    """Форматирует безопасную HTML-метку продавца."""
    if username:
        return f"@{html.escape(username.lstrip('@'))}"
    if telegram_id:
        return f"id{int(telegram_id)}"
    return "участника"


def format_review_group_post(
    title: str,
    buyer_label: str,
    seller_label: str,
    review_text: str,
    hashtag: str,
) -> str:
    """Формирует HTML-пост с отзывом для публикации в топик фидбэков."""
    clean_tag = normalize_hashtag(hashtag) or "feedback"
    safe_title = html.escape((title or "Товар или услуга").strip())
    safe_review = html.escape((review_text or "").strip())
    return (
        f"💬 <b>Отзыв о сделке:</b> «{safe_title}»\n"
        f"👤 {buyer_label} → {seller_label}\n\n"
        f"{safe_review}\n\n"
        f"#{clean_tag}"
    )

# app/services/deal_reviews.py
"""Чистая логика подбора правила хэштега, ссылок на посты, карточек репутации и отзывов по сделкам."""
import html
from typing import Any, Dict, Iterable, List, Optional, Tuple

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


def build_telegram_post_url(chat_id: Optional[int], message_id: Optional[int]) -> Optional[str]:
    """Формирует прямую ссылку https://t.me/c/<id>/<message_id> на сообщение в супергруппе."""
    if not chat_id or not message_id:
        return None
    try:
        cid = int(chat_id)
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    if mid <= 0:
        return None
    cid_str = str(cid)
    if cid_str.startswith("-100"):
        clean_id = cid_str[4:]
    elif cid_str.startswith("-"):
        clean_id = cid_str[1:]
    else:
        clean_id = cid_str
    if not clean_id.isdigit():
        return None
    return f"https://t.me/c/{clean_id}/{mid}"


def format_lot_hashtag(offer_id: Optional[int]) -> Optional[str]:
    """Короткий стабильный тег лота без пробелов (не ломается при изменении названия товара)."""
    if not offer_id:
        return None
    try:
        oid = int(offer_id)
    except (TypeError, ValueError):
        return None
    return f"лот_{oid}" if oid > 0 else None


def format_offer_title_link(title: str, offer_url: Optional[str] = None) -> str:
    """Возвращает HTML-название лота — кликабельной ссылкой, если исходный пост доступен."""
    safe_title = html.escape((title or "Товар или услуга").strip())
    if offer_url:
        safe_url = html.escape(offer_url, quote=True)
        return f'<a href="{safe_url}">«{safe_title}»</a>'
    return f"«{safe_title}»"


def format_review_group_post(
    title: str,
    buyer_label: str,
    seller_label: str,
    review_text: str,
    hashtag: str,
    offer_id: Optional[int] = None,
    offer_url: Optional[str] = None,
) -> str:
    """Формирует HTML-пост с отзывом для публикации в топик фидбэков."""
    clean_tag = normalize_hashtag(hashtag) or "feedback"
    title_html = format_offer_title_link(title, offer_url)
    safe_review = html.escape((review_text or "").strip())
    tags = [f"#{clean_tag}"]
    lot_tag = format_lot_hashtag(offer_id)
    if lot_tag:
        tags.append(f"#{lot_tag}")
    return (
        f"<b>Отзыв о сделке:</b> {title_html}\n"
        f"{buyer_label} → {seller_label}\n\n"
        f"{safe_review}\n\n"
        f"{' '.join(tags)}"
    )


def _format_review_date(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%d.%m.%Y")
    return str(value)[:10]


def _format_single_review_block(
    rev: Dict[str, Any],
    include_title: bool = True,
    group_chat_id: Optional[int | str] = None,
) -> str:
    date_str = _format_review_date(rev.get("created_at"))
    buyer = format_seller_label(rev.get("buyer_username"), rev.get("buyer_telegram_id"))
    header_parts = [p for p in [date_str, buyer] if p]
    header = " · ".join(header_parts)
    if include_title:
        offer_url = build_telegram_post_url(rev.get("offer_chat_id"), rev.get("offer_message_id"))
        title_html = format_offer_title_link(rev.get("offer_title") or "Сделка", offer_url)
        top = f"<b>{title_html}</b>\n<i>{header}</i>" if header else f"<b>{title_html}</b>"
    else:
        top = f"<i>{header}</i>" if header else "<i>Отзыв</i>"
    raw_body = (rev.get("review_text") or "").strip()
    is_truncated = len(raw_body) > 500
    if is_truncated:
        raw_body = raw_body[:497].rstrip() + "..."
    body = html.escape(raw_body)
    review_url = build_telegram_post_url(group_chat_id, rev.get("group_message_id"))
    if is_truncated and review_url:
        return f"{top}\n{body}\n<a href=\"{html.escape(review_url, quote=True)}\">Читать полностью →</a>"
    return f"{top}\n{body}"


def format_profile_card_text(
    profile: Dict[str, Any],
    reviews: List[Dict[str, Any]],
    page: int = 0,
    page_size: int = 5,
    total_reviews: Optional[int] = None,
    group_chat_id: Optional[int | str] = None,
) -> str:
    """Формирует публичную карточку участника без приватных финансовых данных."""
    username = profile.get("username")
    tg_id = profile.get("telegram_id")
    display = f"@{html.escape(username.lstrip('@'))}" if username else f"Участник id{tg_id}"
    sales_count = int(profile.get("completed_sales_count") or 0)
    active_count = int(profile.get("active_offers_count") or 0)
    reviews_count = int(total_reviews if total_reviews is not None else (profile.get("reviews_count") or 0))

    stats_lines = [
        f"Завершено сделок (как продавец/исполнитель): <b>{sales_count}</b>",
        f"Отзывов: <b>{reviews_count}</b>",
    ]
    if active_count > 0:
        stats_lines.append(f"Активных лотов: <b>{active_count}</b>")

    parts = [f"<b>Профиль: {display}</b>", "", "\n".join(stats_lines)]
    if reviews:
        total_pages = max(1, (reviews_count + page_size - 1) // page_size)
        page_label = f" ({page + 1}/{total_pages})" if total_pages > 1 else ""
        parts.append("")
        parts.append(f"<b>Отзывы{page_label}:</b>")
        for rev in reviews:
            parts.append("")
            parts.append(_format_single_review_block(rev, include_title=True, group_chat_id=group_chat_id))
    else:
        parts.append("")
        parts.append("<i>Отзывов пока нет.</i>")
    return "\n".join(parts)


def format_offer_reviews_text(
    offer_title: str,
    seller_label: str,
    reviews: List[Dict[str, Any]],
    offer_url: Optional[str] = None,
    page: int = 0,
    page_size: int = 5,
    total_reviews: Optional[int] = None,
    group_chat_id: Optional[int | str] = None,
) -> str:
    """Формирует список отзывов для конкретного лота."""
    title_html = format_offer_title_link(offer_title, offer_url)
    count = int(total_reviews if total_reviews is not None else len(reviews))
    parts = [
        f"<b>Отзывы о товаре:</b> {title_html}",
        f"Продавец: {seller_label} · Всего отзывов: <b>{count}</b>",
    ]
    if reviews:
        total_pages = max(1, (count + page_size - 1) // page_size)
        if total_pages > 1:
            parts.append(f"<i>Страница {page + 1} из {total_pages}</i>")
        for rev in reviews:
            parts.append("")
            parts.append(_format_single_review_block(rev, include_title=False, group_chat_id=group_chat_id))
    else:
        parts.append("")
        parts.append("<i>На этот лот пока нет отзывов — посмотрите все отзывы о продавце в профиле.</i>")
    return "\n".join(parts)

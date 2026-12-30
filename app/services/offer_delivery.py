# app/services/offer_delivery.py
"""Чистые хелперы для скрытой ссылки / доступа, выдаваемой покупателю после оплаты объявления."""
from __future__ import annotations

import re
from html import escape
from typing import Optional

MAX_DELIVERY_LINK_CHARS = 1000
_URL_RE = re.compile(r'https?://[^\s<>"\'\)]+', re.IGNORECASE)
_TRAILING_PUNCT = '.,;:!?»›]"\''


def _strip_trailing_punct(url: str) -> str:
    return url.rstrip(_TRAILING_PUNCT)


def extract_first_url(text: Optional[str]) -> Optional[str]:
    """Извлекает первую http/https-ссылку из текста или возвращает None."""
    if not text:
        return None
    match = _URL_RE.search(text)
    if not match:
        return None
    cleaned = _strip_trailing_punct(match.group(0))
    if not cleaned.lower().startswith(("http://", "https://")):
        return None
    return cleaned


def build_delivery_button_url(delivery_link: Optional[str]) -> Optional[str]:
    """Возвращает безопасный URL для inline-кнопки Telegram (только http/https)."""
    url = extract_first_url(delivery_link)
    if not url or len(url) > 512:
        return None
    return url


def normalize_delivery_link(raw: Optional[str]) -> str:
    """Нормализует текст скрытой ссылки/доступа. Кидает ValueError при пустом или слишком длинном вводе."""
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("empty_delivery_link")
    if len(cleaned) > MAX_DELIVERY_LINK_CHARS:
        raise ValueError("delivery_link_too_long")
    return cleaned


def format_delivery_block_html(delivery_link: Optional[str]) -> str:
    """Безопасно форматирует скрытую ссылку/текст доступа для личного сообщения покупателю (HTML)."""
    cleaned = (delivery_link or "").strip()
    if not cleaned:
        return ""
    parts: list[str] = []
    last_end = 0
    for match in _URL_RE.finditer(cleaned):
        start, end = match.span()
        raw_url = match.group(0)
        url = _strip_trailing_punct(raw_url)
        tail = raw_url[len(url):]
        parts.append(escape(cleaned[last_end:start]))
        safe_url = escape(url, quote=True)
        parts.append(f'<a href="{safe_url}">{escape(url)}</a>')
        if tail:
            parts.append(escape(tail))
        last_end = end
    parts.append(escape(cleaned[last_end:]))
    return "".join(parts)


def format_preview_delivery_note(delivery_link: Optional[str]) -> str:
    """Приватная строка для предпросмотра и меню редактирования продавца (в группе НЕ показывается)."""
    cleaned = (delivery_link or "").strip()
    if not cleaned:
        return ""
    return (
        "\n\n🔒 <b>Авто-ссылка для покупателя (в группе скрыта):</b>\n"
        f"{format_delivery_block_html(cleaned)}"
    )

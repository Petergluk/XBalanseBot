# tests/test_offer_delivery.py
"""Юнит-тесты скрытой ссылки автодоставки для объявлений Игромаркета."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.offer_delivery import (
    MAX_DELIVERY_LINK_CHARS,
    build_delivery_button_url,
    extract_first_url,
    format_delivery_block_html,
    format_preview_delivery_note,
    normalize_delivery_link,
)

try:
    os.environ.setdefault("BOT_TOKEN", "123456:TEST_TOKEN")
    os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost/db")
    os.environ.setdefault("MAIN_GROUP_ID", "-1001234567890")
    os.environ.setdefault("SUPER_ADMIN_ID", "1")
    from app.keyboards import (
        get_deal_confirm_button_keyboard,
        get_offer_delivery_link_skip_keyboard,
        get_offer_draft_edit_keyboard,
        get_offer_live_edit_keyboard,
        get_pending_deals_keyboard,
    )
    HAS_AIOGRAM = True
except ModuleNotFoundError:
    HAS_AIOGRAM = False


class OfferDeliveryServiceTests(unittest.TestCase):
    def test_extract_first_url(self):
        self.assertIsNone(extract_first_url(None))
        self.assertIsNone(extract_first_url(""))
        self.assertIsNone(extract_first_url("Без ссылки, код 1234"))
        self.assertIsNone(extract_first_url("javascript:alert(1)"))
        self.assertEqual(
            extract_first_url("https://zoom.us/j/123456"),
            "https://zoom.us/j/123456",
        )
        self.assertEqual(
            extract_first_url("Вход: https://t.me/+abcDEF123, код: 4242"),
            "https://t.me/+abcDEF123",
        )
        self.assertEqual(
            extract_first_url("(ссылка https://example.com/path?a=1&b=2)."),
            "https://example.com/path?a=1&b=2",
        )

    def test_build_delivery_button_url(self):
        self.assertEqual(
            build_delivery_button_url("Zoom: https://zoom.us/j/999\nПароль: 777"),
            "https://zoom.us/j/999",
        )
        self.assertIsNone(build_delivery_button_url("Пароль от архива: 777"))
        self.assertIsNone(build_delivery_button_url("https://example.com/" + "a" * 600))

    def test_normalize_delivery_link(self):
        self.assertEqual(
            normalize_delivery_link("  https://zoom.us/j/1  \nКод: 123  "),
            "https://zoom.us/j/1  \nКод: 123",
        )
        with self.assertRaisesRegex(ValueError, "empty_delivery_link"):
            normalize_delivery_link("   ")
        with self.assertRaisesRegex(ValueError, "delivery_link_too_long"):
            normalize_delivery_link("x" * (MAX_DELIVERY_LINK_CHARS + 1))

    def test_format_delivery_block_html_escapes_and_links(self):
        rendered = format_delivery_block_html(
            "<b>Zoom</b>: https://zoom.us/j/123?pwd=a&b=2, код <42>"
        )
        self.assertIn("&lt;b&gt;Zoom&lt;/b&gt;", rendered)
        self.assertIn("&lt;42&gt;", rendered)
        self.assertIn(
            '<a href="https://zoom.us/j/123?pwd=a&amp;b=2">https://zoom.us/j/123?pwd=a&amp;b=2</a>',
            rendered,
        )
        self.assertEqual(format_delivery_block_html(None), "")

    def test_format_preview_delivery_note(self):
        self.assertEqual(format_preview_delivery_note(None), "")
        self.assertEqual(format_preview_delivery_note("   "), "")
        note = format_preview_delivery_note("https://t.me/+secret")
        self.assertIn("скрыта", note)
        self.assertIn("https://t.me/+secret", note)


@unittest.skipUnless(HAS_AIOGRAM, "aiogram not installed in this environment")
class OfferDeliveryKeyboardTests(unittest.TestCase):
    def _all_buttons(self, markup):
        return [btn for row in markup.inline_keyboard for btn in row]

    def test_draft_and_live_edit_keyboards_by_type(self):
        offer_draft_cbs = [b.callback_data for b in self._all_buttons(get_offer_draft_edit_keyboard("offer"))]
        req_draft_cbs = [b.callback_data for b in self._all_buttons(get_offer_draft_edit_keyboard("request"))]
        self.assertIn("offer_draft_edit:delivery_link", offer_draft_cbs)
        self.assertNotIn("offer_draft_edit:delivery_link", req_draft_cbs)

        offer_live_cbs = [b.callback_data for b in self._all_buttons(get_offer_live_edit_keyboard(10, "offer"))]
        req_live_cbs = [b.callback_data for b in self._all_buttons(get_offer_live_edit_keyboard(10, "request"))]
        self.assertIn("offer_live_edit:10:delivery_link", offer_live_cbs)
        self.assertNotIn("offer_live_edit:10:delivery_link", req_live_cbs)

    def test_skip_and_buyer_keyboards(self):
        skip_cbs = [b.callback_data for b in self._all_buttons(get_offer_delivery_link_skip_keyboard())]
        self.assertTrue(any("skip_delivery_link" in (c or "") for c in skip_cbs))

        btns_no_url = self._all_buttons(get_deal_confirm_button_keyboard(7))
        self.assertEqual(len(btns_no_url), 1)

        btns_with_url = self._all_buttons(
            get_deal_confirm_button_keyboard(7, delivery_url="https://zoom.us/j/777")
        )
        self.assertEqual(btns_with_url[0].url, "https://zoom.us/j/777")
        self.assertIn("done", btns_with_url[1].callback_data)

        pending_kb = get_pending_deals_keyboard([
            {"id": 11, "title": "Разовый эфир", "delivery_link": "Вход: https://zoom.us/j/111"},
            {"id": 12, "title": "Консультация", "delivery_link": None},
        ])
        pending_btns = self._all_buttons(pending_kb)
        urls = [b.url for b in pending_btns if b.url]
        self.assertEqual(urls, ["https://zoom.us/j/111"])


if __name__ == "__main__":
    unittest.main()

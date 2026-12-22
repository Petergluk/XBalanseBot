# tests/test_media_cards.py
import unittest

from app.services.media_cards import (
    CAPTION_SAFE_LIMIT,
    TELEGRAM_CAPTION_LIMIT,
    can_fit_caption,
    caption_overflow_warning,
    caption_plain_length,
    effective_event_photo_id,
    strip_html_tags,
)


class TestMediaCards(unittest.TestCase):
    def test_strip_html_tags_and_entities(self):
        raw = "<b>Привет</b> &amp; <i>мир</i>"
        self.assertEqual(strip_html_tags(raw), "Привет & мир")
        self.assertEqual(caption_plain_length(raw), len("Привет & мир"))

    def test_can_fit_caption_counts_plain_text_not_tags(self):
        body = "а" * 1015
        html_text = f"<b><i>{body}</i></b>"
        self.assertGreater(len(html_text), TELEGRAM_CAPTION_LIMIT)
        self.assertEqual(caption_plain_length(html_text), 1015)
        self.assertTrue(can_fit_caption(html_text, limit=CAPTION_SAFE_LIMIT))

        too_long = "а" * 1025
        self.assertFalse(can_fit_caption(too_long, limit=CAPTION_SAFE_LIMIT))

    def test_effective_event_photo_id_inheritance(self):
        self.assertEqual(
            effective_event_photo_id({"photo_id": "evt_123", "activity_photo_id": "act_456"}),
            "evt_123",
        )
        self.assertEqual(
            effective_event_photo_id({"photo_id": None, "activity_photo_id": "act_456"}),
            "act_456",
        )
        self.assertIsNone(effective_event_photo_id({"photo_id": None, "activity_photo_id": None}))
        self.assertIsNone(effective_event_photo_id(None))

    def test_caption_overflow_warning_includes_numbers(self):
        msg = caption_overflow_warning(1150)
        self.assertIn("1150", msg)
        self.assertIn("1024", msg)


if __name__ == "__main__":
    unittest.main()

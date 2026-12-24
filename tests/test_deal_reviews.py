# tests/test_deal_reviews.py
import unittest
from datetime import datetime, timezone

from app.services.deal_reviews import (
    build_telegram_post_url,
    format_buyer_label,
    format_lot_hashtag,
    format_offer_reviews_text,
    format_offer_title_link,
    format_profile_card_text,
    format_review_group_post,
    format_seller_label,
    normalize_hashtag,
    pick_feedback_rule,
    validate_review_text,
)


class TestDealReviews(unittest.TestCase):
    def test_normalize_hashtag(self):
        self.assertEqual(normalize_hashtag("  #Feedback "), "feedback")
        self.assertEqual(normalize_hashtag("Фидбэк"), "фидбэк")
        self.assertEqual(normalize_hashtag(""), "")

    def test_pick_feedback_rule_priority(self):
        rules = [
            {"id": 1, "hashtag": "hello", "is_active": True},
            {"id": 2, "hashtag": "отзыв", "is_active": True},
            {"id": 3, "hashtag": "фидбэк", "is_active": True},
        ]
        self.assertEqual(pick_feedback_rule(rules)["id"], 3)

        rules_with_feedback = rules + [{"id": 4, "hashtag": "#Feedback", "is_active": True}]
        self.assertEqual(pick_feedback_rule(rules_with_feedback)["id"], 4)

    def test_pick_feedback_rule_skips_inactive(self):
        rules = [
            {"id": 1, "hashtag": "feedback", "is_active": False},
            {"id": 2, "hashtag": "отзыв", "is_active": True},
        ]
        self.assertEqual(pick_feedback_rule(rules)["id"], 2)
        self.assertIsNone(pick_feedback_rule([{"id": 1, "hashtag": "feedback", "is_active": False}]))

    def test_validate_review_text(self):
        self.assertEqual(validate_review_text("   ", min_chars=0), ("", "empty"))
        self.assertEqual(validate_review_text("ок", min_chars=10), ("ок", "too_short"))
        self.assertEqual(validate_review_text("Отличная практика!", min_chars=10), ("Отличная практика!", None))
        cleaned, err = validate_review_text("a" * 50, min_chars=5, max_chars=20)
        self.assertEqual(err, "too_long")
        self.assertEqual(len(cleaned), 50)

    def test_build_telegram_post_url_and_lot_hashtag(self):
        self.assertEqual(build_telegram_post_url(-1001234567890, 42), "https://t.me/c/1234567890/42")
        self.assertIsNone(build_telegram_post_url(-1001234567890, None))
        self.assertIsNone(build_telegram_post_url(None, 42))
        self.assertEqual(format_lot_hashtag(42), "лот_42")
        self.assertIsNone(format_lot_hashtag(None))

    def test_format_review_group_post_escapes_html_adds_link_and_tags(self):
        post = format_review_group_post(
            title="Разбор <причинности>",
            buyer_label="@alice",
            seller_label="@bob",
            review_text="Очень помогло & <классно>",
            hashtag="#Фидбэк",
            offer_id=17,
            offer_url="https://t.me/c/12345/99",
        )
        self.assertIn('<a href="https://t.me/c/12345/99">«Разбор &lt;причинности&gt;»</a>', post)
        self.assertIn("Очень помогло &amp; &lt;классно&gt;", post)
        self.assertTrue(post.endswith("#фидбэк #лот_17"))

    def test_format_profile_card_hides_private_fields_and_keeps_deleted_offer_reviews(self):
        profile = {
            "username": "bob",
            "telegram_id": 222,
            "balance": -9999,
            "completed_sales_count": 7,
            "active_offers_count": 2,
            "reviews_count": 1,
        }
        reviews = [
            {
                "offer_title": "Старая удалённая практика",
                "offer_chat_id": None,
                "offer_message_id": None,
                "buyer_username": "alice",
                "review_text": "Очень бережно и глубоко.",
                "created_at": datetime(2026, 12, 20, tzinfo=timezone.utc),
            }
        ]
        card = format_profile_card_text(profile, reviews)
        self.assertIn("@bob", card)
        self.assertIn("7", card)
        self.assertIn("Старая удалённая практика", card)
        self.assertIn("20.12.2026 · @alice", card)
        self.assertNotIn("-9999", card)

    def test_format_offer_reviews_text(self):
        text = format_offer_reviews_text(
            offer_title="Консультация",
            seller_label="@bob",
            reviews=[
                {
                    "buyer_username": "alice",
                    "review_text": "Понятно и по делу",
                    "created_at": datetime(2026, 12, 21, tzinfo=timezone.utc),
                }
            ],
            offer_url="https://t.me/c/123/45",
            total_reviews=1,
        )
        self.assertIn('<a href="https://t.me/c/123/45">«Консультация»</a>', text)
        self.assertIn("Понятно и по делу", text)
        self.assertEqual(format_offer_title_link("Без ссылки", None), "«Без ссылки»")

    def test_labels(self):
        self.assertEqual(format_buyer_label("alice", "Alice", 123), "@alice")
        self.assertEqual(
            format_buyer_label(None, "Alice <A>", 123),
            '<a href="tg://user?id=123">Alice &lt;A&gt;</a>',
        )
        self.assertEqual(format_seller_label("bob", 456), "@bob")
        self.assertEqual(format_seller_label(None, 456), "id456")
        self.assertEqual(format_seller_label(None, None), "участника")


    def test_profile_truncation_is_html_safe_and_links_full_post(self):
        long_text = "word " * 98 + '"quoted" ' * 10
        profile = {"telegram_id": 1, "username": "seller", "completed_sales_count": 1, "active_offers_count": 1, "reviews_count": 1}
        reviews = [{
            "offer_title": "Консультация",
            "buyer_username": "buyer",
            "buyer_telegram_id": 2,
            "review_text": long_text,
            "group_message_id": 777,
            "created_at": "2026-12-23",
        }]
        rendered = format_profile_card_text(profile, reviews, group_chat_id=-1001234567890)
        self.assertIn("https://t.me/c/1234567890/777", rendered)
        self.assertIn("Читать полностью →", rendered)
        # Не должно быть разорванных HTML-сущностей вида &quo... или &am...
        import re
        self.assertIsNone(re.search(r"&(?!lt;|gt;|amp;|quot;|#\d+;)[^\s]*\.\.\.", rendered))

        # Короткий отзыв — без лишней ссылки
        short_rev = [{**reviews[0], "review_text": "Всё супер!"}]
        rendered_short = format_profile_card_text(profile, short_rev, group_chat_id=-1001234567890)
        self.assertNotIn("Читать полностью →", rendered_short)


if __name__ == "__main__":
    unittest.main()

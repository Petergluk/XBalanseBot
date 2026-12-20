# tests/test_deal_reviews.py
import unittest

from app.services.deal_reviews import (
    format_buyer_label,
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

    def test_format_review_group_post_escapes_html_and_adds_tag(self):
        post = format_review_group_post(
            title="Разбор <причинности>",
            buyer_label="@alice",
            seller_label="@bob",
            review_text="Очень помогло & <классно>",
            hashtag="#Фидбэк",
        )
        self.assertIn("«Разбор &lt;причинности&gt;»", post)
        self.assertIn("Очень помогло &amp; &lt;классно&gt;", post)
        self.assertTrue(post.endswith("#фидбэк"))

    def test_labels(self):
        self.assertEqual(format_buyer_label("alice", "Alice", 123), "@alice")
        self.assertEqual(
            format_buyer_label(None, "Alice <A>", 123),
            '<a href="tg://user?id=123">Alice &lt;A&gt;</a>',
        )
        self.assertEqual(format_seller_label("bob", 456), "@bob")
        self.assertEqual(format_seller_label(None, 456), "id456")
        self.assertEqual(format_seller_label(None, None), "участника")


if __name__ == "__main__":
    unittest.main()

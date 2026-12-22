# tests/test_activity_announce.py
import unittest

from app.services.activity_announce import (
    MAX_ANNOUNCE_EVENT_BUTTONS,
    MAX_BUTTON_TEXT_LEN,
    build_activity_announce_dm_rows,
    build_activity_announce_group_rows,
    build_announce_admin_rows,
    build_announce_event_button_label,
    format_activity_announce_text,
)


class TestActivityAnnounce(unittest.TestCase):
    def test_format_activity_announce_text(self):
        txt = format_activity_announce_text("Утренний эмбодимент", "Описание <b>практики</b>")
        self.assertEqual(txt, "<b>Утренний эмбодимент</b>\n\nОписание <b>практики</b>")

        txt2 = format_activity_announce_text("A & B", "Тело", intro_text="Новый <набор>!")
        self.assertEqual(txt2, "Новый &lt;набор&gt;!\n\n<b>A &amp; B</b>\n\nТело")

    def test_build_announce_event_button_label_truncation(self):
        lbl = build_announce_event_button_label("Практика Валяния", "Понедельник", "08:30")
        self.assertEqual(lbl, "Понедельник, Практика Валяния в 08:30")

        long_lbl = build_announce_event_button_label("Очень длинное название практики " * 3, "Понедельник", "08:30")
        self.assertLessEqual(len(long_lbl), MAX_BUTTON_TEXT_LEN)
        self.assertTrue(long_lbl.endswith("…"))

    def test_dm_rows_cap_and_subscribe_toggle(self):
        events = [{"id": i, "label": f"День, Событие {i} в 08:30"} for i in range(1, 11)]
        rows = build_activity_announce_dm_rows(7, events, include_subscribe=True)
        self.assertEqual(len(rows), MAX_ANNOUNCE_EVENT_BUTTONS + 2)
        self.assertEqual(rows[-2][0]["kind"], "subscribe")
        self.assertEqual(rows[-1][0]["kind"], "view")

        rows_sub = build_activity_announce_dm_rows(7, events[:2], include_subscribe=False)
        self.assertEqual(len(rows_sub), 3)
        self.assertEqual(rows_sub[-1][0]["kind"], "view")

    def test_group_rows_use_deeplinks(self):
        events = [
            {"id": 10, "label": "Понедельник, Практика Валяния в 08:30"},
            {"id": 11, "label": "Среда, Вертикальная практика в 08:30"},
        ]
        rows = build_activity_announce_group_rows(5, events, "@XBalanseBot", include_subscribe=True)
        self.assertEqual(rows[0][0]["url"], "https://t.me/XBalanseBot?start=event_10")
        self.assertEqual(rows[1][0]["url"], "https://t.me/XBalanseBot?start=event_11")
        self.assertEqual(rows[2][0]["url"], "https://t.me/XBalanseBot?start=sub_act_5")
        self.assertEqual(rows[3][0]["url"], "https://t.me/XBalanseBot?start=act_5")

    def test_admin_rows_and_callback_lengths(self):
        rows_no_intro = build_announce_admin_rows(123, 42, has_intro=False)
        for row in rows_no_intro:
            for item in row:
                fake_cb = f"act:{item['action']}:{item['activity_id']}"
                self.assertLessEqual(len(fake_cb.encode("utf-8")), 64)
        self.assertIn("42", rows_no_intro[0][0]["text"])

        rows_intro = build_announce_admin_rows(123, 42, has_intro=True)
        self.assertEqual(len(rows_intro[3]), 2)


if __name__ == "__main__":
    unittest.main()

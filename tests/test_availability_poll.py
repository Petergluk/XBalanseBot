# tests/test_availability_poll.py
"""Юнит-тесты движка опросов удобного времени и тепловой карты MSK."""
import unittest
from datetime import datetime, timezone

from app.services.availability_poll import (
    ALL_SLOTS_MASK,
    SLOT_HOURS,
    compute_availability_heatmap,
    count_selected_slots,
    expand_response_to_msk_hours,
    format_availability_results_html,
    format_local_hour_for_offset,
    format_utc_offset,
    next_scope,
    normalize_scope,
    scope_label,
    slot_label,
    toggle_slot_bit,
    toggle_weekend_both,
)


class AvailabilityPollTests(unittest.TestCase):
    def test_scope_helpers(self):
        self.assertEqual(normalize_scope(None), "weekend")
        self.assertEqual(normalize_scope("weird"), "weekend")
        self.assertEqual(normalize_scope("weekday"), "weekday")
        self.assertEqual(normalize_scope("both"), "both")
        self.assertEqual(next_scope("weekend"), "both")
        self.assertEqual(next_scope("both"), "weekday")
        self.assertEqual(next_scope("weekday"), "weekend")
        self.assertIn("Выходные", scope_label("weekend"))
        self.assertIn("Будни", scope_label("weekday"))
        self.assertIn("и", scope_label("both"))

    def test_slot_labels_and_mask_toggles(self):
        self.assertEqual(len(SLOT_HOURS), 9)
        self.assertEqual(slot_label(0), "06–08")
        self.assertEqual(slot_label(2), "10–12")
        self.assertEqual(slot_label(8), "22–24")
        self.assertEqual(ALL_SLOTS_MASK, 511)

        m = toggle_slot_bit(0, 2)
        self.assertEqual(m, 1 << 2)
        m = toggle_slot_bit(m, 2)
        self.assertEqual(m, 0)

        # Toggle both when neither is on -> turns both on
        sat, sun = toggle_weekend_both(0, 0, 2)
        self.assertEqual((sat, sun), (1 << 2, 1 << 2))
        # Toggle both when only sat is on -> turns both on
        sat, sun = toggle_weekend_both(1 << 2, 0, 2)
        self.assertEqual((sat, sun), (1 << 2, 1 << 2))
        # Toggle both when both are on -> turns both off
        sat, sun = toggle_weekend_both(1 << 2, 1 << 2, 2)
        self.assertEqual((sat, sun), (0, 0))

        self.assertEqual(count_selected_slots(sat_mask=0b11, sun_mask=0b01, wd_mask=0b111, scope="weekend"), 3)
        self.assertEqual(count_selected_slots(sat_mask=0b11, sun_mask=0b01, wd_mask=0b111, scope="weekday"), 3)
        self.assertEqual(count_selected_slots(sat_mask=0b11, sun_mask=0b01, wd_mask=0b111, scope="both"), 6)

    def test_timezone_formatting(self):
        self.assertEqual(format_utc_offset(3), "МСК (UTC+3)")
        self.assertEqual(format_utc_offset(0), "UTC+0")
        self.assertEqual(format_utc_offset(5), "UTC+5")
        self.assertEqual(format_utc_offset(-8), "UTC−8")

        now_utc = datetime(2026, 12, 25, 10, 30, tzinfo=timezone.utc)
        self.assertEqual(format_local_hour_for_offset(3, now_utc), "13:30")
        self.assertEqual(format_local_hour_for_offset(-8, now_utc), "02:30")
        self.assertEqual(format_local_hour_for_offset(14, now_utc), "00:30")

    def test_expand_response_msk_standard_and_midnight_rollover(self):
        # User in MSK selects Sat 10-12 (slot idx 2)
        res_msk = expand_response_to_msk_hours(utc_offset_hours=3, sat_mask=(1 << 2), scope="weekend")
        self.assertEqual(res_msk["sat"], {10, 11})
        self.assertEqual(res_msk["sun"], set())

        # User in UTC-8 (delta +11h to MSK) selects Sat 14-16 (idx 4) -> MSK Sun 01-03
        res_la = expand_response_to_msk_hours(utc_offset_hours=-8, sat_mask=(1 << 4), scope="weekend")
        self.assertEqual(res_la["sat"], set())
        self.assertEqual(res_la["sun"], {1, 2})

        # User in UTC+2 (odd offset: delta +1h to MSK) selects Sat 16-18 (idx 5) -> MSK Sat 17-19
        res_berlin = expand_response_to_msk_hours(utc_offset_hours=2, sat_mask=(1 << 5), scope="weekend")
        self.assertEqual(res_berlin["sat"], {17, 18})

        # Scope filtering ignores masked weekday bits in weekend-only poll
        res_filtered = expand_response_to_msk_hours(utc_offset_hours=3, sat_mask=(1 << 2), wd_mask=ALL_SLOTS_MASK, scope="weekend")
        self.assertEqual(res_filtered["wd"], set())

    def test_compute_heatmap_and_top_windows(self):
        responses = [
            # MSK: Sat 18-20 (idx 6) and Sun 12-14 (idx 3)
            {"voter_telegram_id": 1, "utc_offset_hours": 3, "sat_mask": 1 << 6, "sun_mask": 1 << 3, "wd_mask": 1 << 7},
            # MSK: Sat 18-20 (idx 6) and Sun 12-14 (idx 3)
            {"voter_telegram_id": 2, "utc_offset_hours": 3, "sat_mask": (1 << 6) | (1 << 5), "sun_mask": 1 << 3, "wd_mask": 1 << 7},
            # UTC+1 (delta +2h -> MSK): Sat 16-18 (idx 5 -> MSK 18-20)
            {"voter_telegram_id": 3, "utc_offset_hours": 1, "sat_mask": 1 << 5, "sun_mask": 0, "wd_mask": 1 << 6},
        ]
        hm = compute_availability_heatmap(responses, scope="weekend")
        self.assertEqual(hm["total_voters"], 3)
        self.assertEqual(hm["day_order"], ["sat", "sun"])
        self.assertGreaterEqual(len(hm["top_windows"]), 1)
        best = hm["top_windows"][0]
        self.assertEqual(best["day"], "sat")
        self.assertEqual(best["start_h"], 18)
        self.assertEqual(best["count"], 3)

        # Weekday-only scope
        hm_wd = compute_availability_heatmap(responses, scope="weekday")
        self.assertEqual(hm_wd["day_order"], ["wd"])
        self.assertEqual(hm_wd["top_windows"][0]["day"], "wd")
        self.assertEqual(hm_wd["top_windows"][0]["start_h"], 20)
        self.assertEqual(hm_wd["top_windows"][0]["count"], 3)

        # Both scope includes sat, sun, wd
        hm_both = compute_availability_heatmap(responses, scope="both")
        self.assertEqual(hm_both["day_order"], ["sat", "sun", "wd"])

    def test_odd_offset_bucket_and_html_format(self):
        # Empty state
        empty_hm = compute_availability_heatmap([], scope="weekend")
        empty_html = format_availability_results_html("Тест <опрос>", empty_hm, is_anonymous=True)
        self.assertIn("Тест &lt;опрос&gt;", empty_html)
        self.assertIn("Пока никто не отметил", empty_html)

        # Odd offset causes 1-hour overlap on 2-hour grid
        odd_responses = [
            {"voter_telegram_id": 10, "utc_offset_hours": 2, "sat_mask": 1 << 5, "sun_mask": 0, "wd_mask": 0},  # MSK 17-19
            {"voter_telegram_id": 11, "utc_offset_hours": 3, "sat_mask": 1 << 5, "sun_mask": 0, "wd_mask": 0},  # MSK 16-18
        ]
        hm = compute_availability_heatmap(odd_responses, scope="weekend")
        # Both are free during MSK 17-18 (1h), so top 2h window count is 1 each, grid shows any_count=2 on 16-18
        sat_16_18 = next(b for b in hm["buckets"]["sat"] if b["start_h"] == 16)
        self.assertEqual(sat_16_18["count"], 1)
        self.assertEqual(sat_16_18["any_count"], 2)

        html_out = format_availability_results_html(
            "Эфиры <весна>",
            hm,
            is_closed=True,
            is_anonymous=False,
            description="Выбираем & удобное время",
        )
        self.assertIn("Итоги опроса времени", html_out)
        self.assertIn("Эфиры &lt;весна&gt;", html_out)
        self.assertIn("Выбираем &amp; удобное время", html_out)
        self.assertIn("открытый", html_out)
        self.assertIn("★", html_out)
        self.assertIn("<pre>", html_out)


if __name__ == "__main__":
    unittest.main()

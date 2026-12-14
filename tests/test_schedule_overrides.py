# tests/test_schedule_overrides.py
import unittest
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

MOSCOW_TZ = ZoneInfo("Europe/Moscow")


class TestScheduleOverrides(unittest.TestCase):
    def _import_modules(self):
        import sys
        import types
        # Stub optional runtime deps only if running outside bot venv
        if "aiogram" not in sys.modules:
            try:
                import aiogram  # noqa: F401
            except ImportError:
                aiogram_mod = types.ModuleType("aiogram")
                aiogram_mod.Bot = object
                aiogram_mod.Router = lambda: types.SimpleNamespace(
                    message=lambda *a, **kw: (lambda fn: fn),
                    callback_query=lambda *a, **kw: (lambda fn: fn),
                )
                aiogram_mod.F = types.SimpleNamespace(action="action")
                types_mod = types.ModuleType("aiogram.types")
                types_mod.InlineKeyboardButton = lambda **kw: kw
                types_mod.InlineKeyboardMarkup = lambda **kw: kw
                types_mod.Message = object
                types_mod.CallbackQuery = object
                sys.modules["aiogram"] = aiogram_mod
                sys.modules["aiogram.types"] = types_mod
        if "app.database" not in sys.modules:
            try:
                import psycopg  # noqa: F401
            except ImportError:
                db_mod = types.ModuleType("app.database")
                db_mod.db = types.SimpleNamespace()
                sys.modules["app.database"] = db_mod
        if "app.config" not in sys.modules:
            try:
                import dotenv  # noqa: F401
            except ImportError:
                cfg_mod = types.ModuleType("app.config")
                cfg_mod.MAIN_GROUP_ID = -1001234567890
                cfg_mod.CURRENCY_SYMBOL = "Ӫ"
                cfg_mod.DEV_MODE = True
                cfg_mod.GENERAL_ACTIVITY_ID = 1
                cfg_mod.SYSTEM_FUND_USER_ID = 0
                sys.modules["app.config"] = cfg_mod

        from app.utils import (
            get_next_run_info,
            get_next_run_time,
            get_recurring_occurrence_entries,
            parse_reschedule_datetime,
            parse_reschedule_time,
        )
        from app.services.events_digest import (
            collect_weekly_occurrences,
            format_weekly_digest_html,
        )
        return (
            get_next_run_info,
            get_next_run_time,
            get_recurring_occurrence_entries,
            parse_reschedule_datetime,
            parse_reschedule_time,
            collect_weekly_occurrences,
            format_weekly_digest_html,
        )

    def test_parse_time_and_datetime_with_new_year_rollover(self):
        _, _, _, parse_dt, parse_t, _, _ = self._import_modules()

        self.assertEqual(parse_t("20:30"), time(20, 30))
        self.assertEqual(parse_t("9:05"), time(9, 5))
        with self.assertRaises(ValueError):
            parse_t("25:00")

        # Full date
        dt_full = parse_dt("25.12.2026 18:30", reference_date=date(2026, 12, 24))
        self.assertEqual(dt_full, datetime(2026, 12, 25, 18, 30, tzinfo=MOSCOW_TZ))

        # Shorthand same year
        dt_short = parse_dt("25.12 18:30", reference_date=date(2026, 12, 24))
        self.assertEqual(dt_short, datetime(2026, 12, 25, 18, 30, tzinfo=MOSCOW_TZ))

        # Shorthand across New Year boundary: Dec 30 2026 -> Jan 02 2027
        dt_ny = parse_dt("02.01 19:00", reference_date=date(2026, 12, 30))
        self.assertEqual(dt_ny, datetime(2027, 1, 2, 19, 0, tzinfo=MOSCOW_TZ))

        # Reverse boundary: Jan 02 2027 moved back to Dec 30 2026
        dt_rev = parse_dt("30.12 17:00", reference_date=date(2027, 1, 2))
        self.assertEqual(dt_rev, datetime(2026, 12, 30, 17, 0, tzinfo=MOSCOW_TZ))

    def test_next_run_rescheduled_later_same_day_after_base_time(self):
        get_next_run_info, get_next_run_time, *_ = self._import_modules()

        # Mon/Wed/Fri/Sun (0,2,4,6) at 19:00. Wed 2026-12-23 moved to 21:00.
        overrides = [
            {
                "original_date": date(2026, 12, 23),
                "new_datetime": datetime(2026, 12, 23, 21, 0, tzinfo=MOSCOW_TZ),
                "is_cancelled": False,
            }
        ]
        # At Wed 19:30 (base time passed, new time still ahead)
        now = datetime(2026, 12, 23, 19, 30, tzinfo=MOSCOW_TZ)
        nxt, is_resched, orig_d = get_next_run_info(
            "recurring", None, "0,2,4,6", time(19, 0),
            schedule_overrides=overrides, now=now,
        )
        self.assertEqual(nxt, datetime(2026, 12, 23, 21, 0, tzinfo=MOSCOW_TZ))
        self.assertTrue(is_resched)
        self.assertEqual(orig_d, date(2026, 12, 23))

        # After Wed 21:00 finishes, next run is normal Fri 2026-12-25 19:00
        after_wed = datetime(2026, 12, 23, 21, 0, 1, tzinfo=MOSCOW_TZ)
        nxt2, is_resched2, orig_d2 = get_next_run_info(
            "recurring", None, "0,2,4,6", time(19, 0),
            schedule_overrides=overrides, now=after_wed,
        )
        self.assertEqual(nxt2, datetime(2026, 12, 25, 19, 0, tzinfo=MOSCOW_TZ))
        self.assertFalse(is_resched2)
        self.assertEqual(orig_d2, date(2026, 12, 25))

    def test_next_run_moved_to_earlier_day_and_no_double_fire(self):
        get_next_run_info, *_ = self._import_modules()

        # Mon & Wed at 19:00. Wed 2026-12-23 moved EARLIER to Tue 2026-12-22 20:00.
        overrides = [
            {
                "original_date": date(2026, 12, 23),
                "new_datetime": datetime(2026, 12, 22, 20, 0, tzinfo=MOSCOW_TZ),
                "is_cancelled": False,
            }
        ]
        # After Mon 2026-12-21 19:00 runs -> next is Tue 2026-12-22 20:00
        nxt1, is_resched1, orig1 = get_next_run_info(
            "recurring", None, "0,2", time(19, 0),
            schedule_overrides=overrides,
            now=datetime(2026, 12, 21, 19, 0, 1, tzinfo=MOSCOW_TZ),
        )
        self.assertEqual(nxt1, datetime(2026, 12, 22, 20, 0, tzinfo=MOSCOW_TZ))
        self.assertTrue(is_resched1)
        self.assertEqual(orig1, date(2026, 12, 23))

        # After Tue 20:00 runs -> Wed 19:00 does NOT fire; jumps straight to next Mon 2026-12-28 19:00!
        nxt2, is_resched2, orig2 = get_next_run_info(
            "recurring", None, "0,2", time(19, 0),
            schedule_overrides=overrides,
            now=datetime(2026, 12, 22, 20, 0, 1, tzinfo=MOSCOW_TZ),
        )
        self.assertEqual(nxt2, datetime(2026, 12, 28, 19, 0, tzinfo=MOSCOW_TZ))
        self.assertFalse(is_resched2)
        self.assertEqual(orig2, date(2026, 12, 28))

    def test_next_run_cancelled_occurrence_skips_and_reverts_next_week(self):
        get_next_run_info, *_ = self._import_modules()

        # Weekly Thu (3) at 19:00; cancel Thu 2026-12-31 (New Year Eve)
        overrides = [
            {
                "original_date": date(2026, 12, 31),
                "new_datetime": None,
                "is_cancelled": True,
            }
        ]
        now = datetime(2026, 12, 29, 10, 0, tzinfo=MOSCOW_TZ)
        nxt, is_resched, orig_d = get_next_run_info(
            "recurring", None, "3", time(19, 0),
            schedule_overrides=overrides, now=now,
        )
        # Skips 31.12 and automatically reverts to Thu 07.01.2027 19:00
        self.assertEqual(nxt, datetime(2027, 1, 7, 19, 0, tzinfo=MOSCOW_TZ))
        self.assertFalse(is_resched)
        self.assertEqual(orig_d, date(2027, 1, 7))

    def test_weekly_digest_reflects_overrides_and_reverts_following_week(self):
        _, _, _, _, _, collect_weekly_occurrences, format_weekly_digest_html = self._import_modules()

        # 4x/week event: Mon(0), Wed(2), Fri(4), Sun(6) at 19:00
        # For week of Sun 2026-12-20 .. Sun 2026-12-27:
        #   - Wed 23.12 moved to Thu 24.12 at 18:30
        #   - Fri 25.12 cancelled
        event = {
            "id": 42,
            "activity_id": 2,
            "activity_name": "Практики",
            "name": "Утренняя/Вечерняя практика",
            "event_type": "recurring",
            "weekday": "0,2,4,6",
            "event_time": time(19, 0),
            "cost": 100,
            "allow_manual_registration": True,
            "single_cost": 150,
            "end_date": None,
            "last_run": None,
            "schedule_overrides": [
                {
                    "original_date": date(2026, 12, 23),
                    "new_datetime": datetime(2026, 12, 24, 18, 30, tzinfo=MOSCOW_TZ),
                    "is_cancelled": False,
                },
                {
                    "original_date": date(2026, 12, 25),
                    "new_datetime": None,
                    "is_cancelled": True,
                },
            ],
        }

        # Sunday digest on 2026-12-20 at 09:00 (covers 20.12 09:00 .. 27.12 09:00)
        sunday_w1 = datetime(2026, 12, 20, 9, 0, tzinfo=MOSCOW_TZ)
        occ_w1 = collect_weekly_occurrences([event], now=sunday_w1, days=7)
        dts_w1 = [dt for dt, _ in occ_w1]
        self.assertEqual(
            dts_w1,
            [
                datetime(2026, 12, 20, 19, 0, tzinfo=MOSCOW_TZ),  # Sun base
                datetime(2026, 12, 21, 19, 0, tzinfo=MOSCOW_TZ),  # Mon base
                datetime(2026, 12, 24, 18, 30, tzinfo=MOSCOW_TZ), # Wed moved -> Thu 18:30!
                # Fri 25.12 is cancelled -> absent!
            ],
        )
        self.assertTrue(occ_w1[2][1].get("_is_rescheduled"))

        html_text = format_weekly_digest_html(occ_w1, bot_username="testbot", now=sunday_w1)
        self.assertIn("Четверг, 24.12", html_text)
        self.assertIn("18:30 МСК", html_text)
        self.assertIn("(перенесено)", html_text)
        self.assertNotIn("Среда, 23.12", html_text)
        self.assertNotIn("Пятница, 25.12", html_text)

        # Next Sunday digest on 2026-12-27 at 09:00 -> automatically reverted to base schedule!
        sunday_w2 = datetime(2026, 12, 27, 9, 0, tzinfo=MOSCOW_TZ)
        occ_w2 = collect_weekly_occurrences([event], now=sunday_w2, days=7)
        dts_w2 = [dt for dt, _ in occ_w2]
        self.assertEqual(
            dts_w2,
            [
                datetime(2026, 12, 27, 19, 0, tzinfo=MOSCOW_TZ),  # Sun
                datetime(2026, 12, 28, 19, 0, tzinfo=MOSCOW_TZ),  # Mon
                datetime(2026, 12, 30, 19, 0, tzinfo=MOSCOW_TZ),  # Wed back to base!
                datetime(2027, 1, 1, 19, 0, tzinfo=MOSCOW_TZ),    # Fri back to base!
            ],
        )
        self.assertFalse(any(ev.get("_is_rescheduled") for _, ev in occ_w2))

    def test_cross_week_move_into_current_digest_window(self):
        _, _, _, _, _, collect_weekly_occurrences, _ = self._import_modules()

        # Weekly Mon (0) at 19:00; next week's Mon 28.12 moved early into Sat 26.12 16:00
        event = {
            "id": 99,
            "activity_id": 2,
            "activity_name": "Практики",
            "name": "Круг",
            "event_type": "recurring",
            "weekday": "0",
            "event_time": time(19, 0),
            "cost": 0,
            "allow_manual_registration": False,
            "end_date": None,
            "last_run": None,
            "schedule_overrides": [
                {
                    "original_date": date(2026, 12, 28),
                    "new_datetime": datetime(2026, 12, 26, 16, 0, tzinfo=MOSCOW_TZ),
                    "is_cancelled": False,
                }
            ],
        }
        sunday = datetime(2026, 12, 20, 9, 0, tzinfo=MOSCOW_TZ)
        occ = collect_weekly_occurrences([event], now=sunday, days=7)
        self.assertEqual(
            [dt for dt, _ in occ],
            [
                datetime(2026, 12, 21, 19, 0, tzinfo=MOSCOW_TZ),
                datetime(2026, 12, 26, 16, 0, tzinfo=MOSCOW_TZ),
            ],
        )

    def test_same_day_two_occurrences_not_suppressed_by_last_run(self):
        _, _, _, _, _, collect_weekly_occurrences, _ = self._import_modules()

        # Mon & Tue at 19:00; Mon 21.12 moved to Tue 22.12 at 17:00.
        # At Tue 17:01, last_run = Tue 17:00:05. Tue 19:00 must STILL appear!
        event = {
            "id": 77,
            "activity_id": 2,
            "activity_name": "Практики",
            "name": "Занятие",
            "event_type": "recurring",
            "weekday": "0,1",
            "event_time": time(19, 0),
            "cost": 0,
            "allow_manual_registration": False,
            "end_date": None,
            "last_run": datetime(2026, 12, 22, 17, 0, 5, tzinfo=MOSCOW_TZ),
            "schedule_overrides": [
                {
                    "original_date": date(2026, 12, 21),
                    "new_datetime": datetime(2026, 12, 22, 17, 0, tzinfo=MOSCOW_TZ),
                    "is_cancelled": False,
                }
            ],
        }
        now = datetime(2026, 12, 22, 17, 1, tzinfo=MOSCOW_TZ)
        occ = collect_weekly_occurrences([event], now=now, days=7)
        dts = [dt for dt, _ in occ]
        self.assertIn(datetime(2026, 12, 22, 19, 0, tzinfo=MOSCOW_TZ), dts)
        self.assertNotIn(datetime(2026, 12, 22, 17, 0, tzinfo=MOSCOW_TZ), dts)

    def test_occurrence_entries_week_window_includes_moved_in_and_out(self):
        _, _, get_entries, *_ = self._import_modules()

        # Wed 23.12 (week 0: 20.12..26.12) moved to Tue 29.12 (week 1: 27.12..02.01)
        overrides = [
            {
                "original_date": date(2026, 12, 23),
                "new_datetime": datetime(2026, 12, 29, 18, 0, tzinfo=MOSCOW_TZ),
                "is_cancelled": False,
            }
        ]
        w0 = get_entries("2", time(19, 0), date(2026, 12, 20), date(2026, 12, 26), schedule_overrides=overrides)
        self.assertEqual(len(w0), 1)
        self.assertEqual(w0[0]["status"], "rescheduled")
        self.assertEqual(w0[0]["original_date"], date(2026, 12, 23))
        self.assertEqual(w0[0]["effective_dt"], datetime(2026, 12, 29, 18, 0, tzinfo=MOSCOW_TZ))

        w1 = get_entries("2", time(19, 0), date(2026, 12, 27), date(2027, 1, 2), schedule_overrides=overrides)
        # Week 1 shows BOTH the moved-in occurrence (Tue 29.12 18:00) AND the normal Wed 30.12 19:00!
        self.assertEqual(len(w1), 2)
        self.assertEqual(w1[0]["effective_dt"], datetime(2026, 12, 29, 18, 0, tzinfo=MOSCOW_TZ))
        self.assertEqual(w1[0]["status"], "rescheduled")
        self.assertEqual(w1[1]["effective_dt"], datetime(2026, 12, 30, 19, 0, tzinfo=MOSCOW_TZ))
        self.assertEqual(w1[1]["status"], "normal")


if __name__ == "__main__":
    unittest.main()

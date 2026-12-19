# tests/test_majority_judgment.py
"""Unit-тесты чистого движка Majority Judgment (работают без БД и Telegram)."""
import unittest
from app.services.majority_judgment import (
    compute_majority_judgment,
    format_results_html,
    lower_median,
    majority_profile,
)


class TestMajorityJudgment(unittest.TestCase):
    def test_lower_median_odd_and_even(self):
        self.assertIsNone(lower_median([]))
        self.assertEqual(lower_median([5]), 5)
        # По Балински–Лараки при чётном n берётся НИЖНЯЯ медиана:
        self.assertEqual(lower_median([1, 5]), 1)
        self.assertEqual(lower_median([2, 3, 4, 5]), 3)
        self.assertEqual(lower_median([1, 2, 4, 5, 5]), 4)

    def test_profile_breaks_ties_iteratively(self):
        # Оба имеют медиану 4, но у A больше пятёрок (повторный отброс медианы выводит 5 vs 4)
        prof_a = majority_profile([5, 5, 4, 3, 2])
        prof_b = majority_profile([5, 4, 4, 3, 2])
        self.assertEqual(prof_a[0], 4)
        self.assertEqual(prof_b[0], 4)
        self.assertGreater(prof_a, prof_b)

    def test_median_beats_extreme_average_manipulation(self):
        # Вариант "Стабильный": 4,4,4,4,4 (среднее 4.0, медиана 4)
        # Вариант "Полярный": 5,5,1,1,1 (среднее 2.6, медиана 1)
        # Вариант "Спорный": 5,5,3,1,1 (среднее 3.0, медиана 3)
        # По сравнению с обычным средним:
        # Вариант X: 5,5,5,1,1 -> среднее 3.4, медиана 5
        # Вариант Y: 4,4,4,4,4 -> среднее 4.0, медиана 4
        options = [
            {"id": 1, "label": "Стабильный", "position": 0},
            {"id": 2, "label": "Спорный", "position": 1},
            {"id": 3, "label": "Уверенный лидер", "position": 2},
        ]
        votes = {
            1: [4, 4, 4, 4, 4],
            2: [5, 5, 3, 1, 1],
            3: [5, 5, 5, 1, 1],
        }
        results = compute_majority_judgment(options, votes)
        self.assertEqual([r.option_id for r in results], [3, 1, 2])
        self.assertEqual(results[0].median_grade, 5)
        self.assertEqual(results[0].rank, 1)
        self.assertEqual(results[1].median_grade, 4)
        self.assertEqual(results[1].rank, 2)
        self.assertEqual(results[2].median_grade, 3)
        self.assertEqual(results[2].rank, 3)

    def test_tie_gets_same_rank(self):
        options = [
            {"id": 1, "label": "A", "position": 0},
            {"id": 2, "label": "B", "position": 1},
            {"id": 3, "label": "C", "position": 2},
        ]
        votes = {
            1: [5, 4, 3],
            2: [3, 5, 4],
            3: [2, 2, 2],
        }
        results = compute_majority_judgment(options, votes)
        self.assertEqual(results[0].rank, 1)
        self.assertEqual(results[1].rank, 1)
        self.assertEqual(results[2].rank, 3)

    def test_gauge_sign_and_percentages(self):
        options = [{"id": 1, "label": "Пицца", "position": 0}]
        # [5, 5, 4, 4, 1] -> медиана 4; выше (5): 2/5 = 40%; ниже (1): 1/5 = 20% -> '+'
        results = compute_majority_judgment(options, {1: [5, 5, 4, 4, 1]})
        r = results[0]
        self.assertEqual(r.median_grade, 4)
        self.assertEqual(r.above_count, 2)
        self.assertEqual(r.below_count, 1)
        self.assertEqual(r.above_pct, 40)
        self.assertEqual(r.below_pct, 20)
        self.assertEqual(r.gauge_sign, "+")

    def test_zero_votes_sorted_last_and_formatted_safely(self):
        options = [
            {"id": 1, "label": "<script>Без голосов</script>", "position": 0},
            {"id": 2, "label": "С голосом", "position": 1},
        ]
        results = compute_majority_judgment(options, {2: [4]})
        self.assertEqual(results[0].option_id, 2)
        self.assertEqual(results[1].option_id, 1)
        self.assertIsNone(results[1].median_grade)

        html_out = format_results_html(
            title="<b>Выбор</b>",
            results=results,
            total_voters=1,
            is_closed=True,
            is_anonymous=True,
        )
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)
        self.assertIn("Итоги голосования", html_out)


if __name__ == "__main__":
    unittest.main()

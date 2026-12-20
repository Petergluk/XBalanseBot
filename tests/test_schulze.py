# tests/test_schulze.py
"""Unit-тесты чистого движка метода Шульца (работают без БД и Telegram)."""
import unittest
from app.services.schulze import compute_schulze, format_schulze_results_html


class TestSchulze(unittest.TestCase):
    def test_condorcet_cycle_wikipedia_classic(self):
        # Классический пример из статьи о методе Шульца (45 избирателей, 5 кандидатов A..E):
        # Ожидаемый порядок по Шульцу: E > A > C > B > D
        opts = [{"id": i, "label": name, "position": i} for i, name in enumerate(["A", "B", "C", "D", "E"])]
        ballots = []
        # 5: A > C > B > E > D
        ballots.extend([{0: 1, 2: 2, 1: 3, 4: 4, 3: 5}] * 5)
        # 5: A > D > E > C > B
        ballots.extend([{0: 1, 3: 2, 4: 3, 2: 4, 1: 5}] * 5)
        # 8: B > E > D > A > C
        ballots.extend([{1: 1, 4: 2, 3: 3, 0: 4, 2: 5}] * 8)
        # 3: C > A > B > E > D
        ballots.extend([{2: 1, 0: 2, 1: 3, 4: 4, 3: 5}] * 3)
        # 7: C > A > E > B > D
        ballots.extend([{2: 1, 0: 2, 4: 3, 1: 4, 3: 5}] * 7)
        # 2: C > B > A > D > E
        ballots.extend([{2: 1, 1: 2, 0: 3, 3: 4, 4: 5}] * 2)
        # 7: D > C > E > B > A
        ballots.extend([{3: 1, 2: 2, 4: 3, 1: 4, 0: 5}] * 7)
        # 8: E > B > A > D > C
        ballots.extend([{4: 1, 1: 2, 0: 3, 3: 4, 2: 5}] * 8)

        out = compute_schulze(opts, ballots)
        self.assertEqual(out.total_voters, 45)
        self.assertEqual([r.label for r in out.results], ["E", "A", "C", "B", "D"])
        self.assertEqual([r.schulze_wins for r in out.results], [4, 3, 2, 1, 0])

    def test_partial_ballots_rank_selected_above_unselected(self):
        opts = [
            {"id": 1, "label": "Лаб А", "position": 0},
            {"id": 2, "label": "Лаб Б", "position": 1},
            {"id": 3, "label": "Лаб В", "position": 2},
        ]
        # Два избирателя выбрали только Лаб Б (1-е место) -> Б > А и Б > В
        # Один выбрал Лаб А > Лаб В -> А > В
        ballots = [
            {2: 1},
            {2: 1},
            {1: 1, 3: 2},
        ]
        out = compute_schulze(opts, ballots)
        self.assertEqual([r.option_id for r in out.results], [2, 1, 3])
        self.assertEqual(out.pairwise[(2, 1)], 2)
        self.assertEqual(out.pairwise[(1, 3)], 1)

    def test_empty_and_html_escape(self):
        opts = [{"id": 1, "label": "<b>X</b>", "position": 0}, {"id": 2, "label": "Y", "position": 1}]
        out = compute_schulze(opts, [])
        self.assertEqual(out.total_voters, 0)
        html = format_schulze_results_html("<script>t</script>", out, is_closed=True)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("Пока нет ни одного голоса", html)

    def test_exact_tie_gets_same_rank(self):
        opts = [{"id": 1, "label": "A", "position": 0}, {"id": 2, "label": "B", "position": 1}]
        ballots = [{1: 1, 2: 2}, {2: 1, 1: 2}]
        out = compute_schulze(opts, ballots)
        self.assertEqual(out.results[0].rank, 1)
        self.assertEqual(out.results[1].rank, 1)

    def test_matrix_rendered_for_small_polls(self):
        opts = [{"id": i, "label": f"Лаб {i}", "position": i} for i in range(1, 4)]
        ballots = [{1: 1, 2: 2, 3: 3}, {1: 1, 3: 2, 2: 3}, {2: 1, 1: 2, 3: 3}]
        out = compute_schulze(opts, ballots)
        html = format_schulze_results_html("Какую лабу запускаем?", out)
        self.assertIn("Матрица попарных предпочтений", html)
        self.assertIn("<pre>", html)


if __name__ == "__main__":
    unittest.main()

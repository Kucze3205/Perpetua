"""#452: the iteration record shows the Policymaker the mean cache read per turn, for each session and for the iteration."""
import unittest

from fakes import common as c
import session_record as rec
from session_fixtures import SessionCase


def session(cache_read, turns, **tokens):
    return {"tokens": dict({"in": 0, "out": 0, "cache_read": cache_read, "cache_write": 0}, **tokens), "models": {}, "turns": turns}


class SessionCacheReadPerTurnTest(SessionCase):
    def summary(self, **fields):
        n = self.issue()
        c.update_report(n, dict({"cache_read": 7_900_000, "turns": 36}, **fields))
        return rec.session_summary(c.issue(n))

    def test_a_session_with_turns_shows_the_whole_number_mean(self):
        self.assertEqual(self.summary()["cache_read_per_turn"], 219444)         # 7,9M over 36 turns

    def test_a_session_without_turns_has_no_value_not_zero(self):
        s = self.summary(turns=0)
        self.assertIn("cache_read_per_turn", s)
        self.assertIsNone(s["cache_read_per_turn"])

    def test_the_record_names_the_provider_beside_the_model(self):
        s = self.summary(provider="claude", model="claude-fable-5-2")
        self.assertEqual((s["provider"], s["model"]), ("claude", "claude-fable-5-2"))


class IterationCacheReadPerTurnTest(unittest.TestCase):
    def test_is_the_sum_of_cache_reads_over_the_sum_of_turns(self):
        t = rec.token_totals([session(900, 3), session(100, 1)])
        self.assertEqual(t["cache_read_per_turn"], 250)

    def test_a_script_session_adds_its_tokens_but_no_turns(self):
        t = rec.token_totals([session(800, 4), session(50, 0)])
        self.assertEqual((t["cache_read"], t["cache_read_per_turn"]), (850, 212))

    def test_an_iteration_without_turns_has_no_value(self):
        t = rec.token_totals([session(0, 0), session(5, 0)])
        self.assertIn("cache_read_per_turn", t)
        self.assertIsNone(t["cache_read_per_turn"])

    def test_the_existing_totals_are_unchanged(self):
        s = session(60, 2, **{"in": 10, "out": 999, "cache_write": 30})
        s["models"] = {"m1": {"in": 10, "cache_read": 60}}
        t = rec.token_totals([s])
        self.assertEqual((t["in"], t["out"], t["cache_read"], t["cache_write"], t["cache_read_share"]), (10, 999, 60, 30, 0.6))
        self.assertEqual(t["by_model"], {"m1": {"in": 10, "out": 0, "cache_read": 60, "cache_write": 0}})


if __name__ == "__main__":
    unittest.main()

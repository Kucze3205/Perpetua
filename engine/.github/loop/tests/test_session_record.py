"""#452: the iteration record shows the Policymaker the mean cache read per turn, for each session and for the iteration.
#453: and how much of the 5-hour and 7-day limit each pass of a session had used, or that it was not measured."""
import unittest

from fakes import common as c
import owner_gate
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



def windows(five, seven):
    return {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": five, "resetsAt": 1794835200}, "seven_day": {"utilization": seven, "resetsAt": 1794942000}}}}


LIMIT = {"type": "result", "is_error": True, "num_turns": 2, "result": "You've hit your session limit · resets 7:20am (UTC)"}
NOT_MEASURED = {"measured": False}


class SessionLimitSnapshotsTest(SessionCase):
    def snapshots(self, n):
        return rec.session_summary(c.issue(n))["limit_snapshots"]

    def test_a_session_resumed_twice_has_three_snapshots_in_the_order_of_its_passes(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="1", result=LIMIT, stream=[windows(0.5, 0.2), windows(0.97, 0.3)])
        self.w.session(n, report=False, exit_code="1", result=LIMIT, stream=[])
        self.w.session(n, files={"src/a.txt": "A"}, stream=[windows(0.16, 0.52)])
        got = self.snapshots(n)
        self.assertEqual([s.get("five_hour", {}).get("used_pct") for s in got], [97, None, 16])
        self.assertEqual(got[0]["seven_day"], {"used_pct": 30, "resets_at": "2026-11-17T19:00:00Z"})
        self.assertEqual({k: v for k, v in got[1].items() if k != "ended_at"}, NOT_MEASURED)   # not 0, not the pass before
        self.assertTrue(got[0]["measured"] and got[2]["measured"])
        self.assertTrue(all(c.parse_time(s["ended_at"]) for s in got))

    def test_a_script_session_is_not_measured(self):
        n = self.issue("rule")
        self.w.session(n, report=False, exit_code="0", result={}, stream=[windows(0.4, 0.4)])
        self.assertEqual([{k: v for k, v in s.items() if k != "ended_at"} for s in self.snapshots(n)], [NOT_MEASURED])

    def test_the_agent_cannot_set_its_snapshots(self):
        n = self.issue()
        forged = '[{"ended_at": "2030-01-01T00:00:00Z", "measured": true, "five_hour": {"used_pct": 1}}]'
        self.w.session(n, files={"src/a.txt": "A"}, yaml="limit_snapshots: %s\n" % forged, stream=[])
        self.assertEqual([s["measured"] for s in self.snapshots(n)], [False])

    def test_a_session_before_any_pass_has_none(self):
        self.assertEqual(self.snapshots(self.issue()), [])


def with_snapshots(*snaps):
    return dict(session(0, 0), limit_snapshots=list(snaps))


class IterationLimitSnapshotTest(unittest.TestCase):
    def test_is_the_snapshot_of_the_latest_pass_of_all_sessions(self):
        early = {"ended_at": "2026-12-01T10:00:00Z", "measured": True, "five_hour": {"used_pct": 90}}
        late = {"ended_at": "2026-12-01T11:00:00Z", "measured": True, "five_hour": {"used_pct": 3}}
        latest = {"ended_at": "2026-12-01T12:00:00Z", "measured": False}
        t = rec.token_totals([with_snapshots(early, late), with_snapshots(latest)])
        self.assertEqual(t["limit_snapshot"], latest)
        self.assertEqual(rec.token_totals([with_snapshots(late), with_snapshots(early)])["limit_snapshot"], late)

    def test_no_pass_of_any_session_is_no_measurement(self):
        self.assertEqual(rec.token_totals([with_snapshots(), with_snapshots()])["limit_snapshot"], NOT_MEASURED)
        self.assertEqual(rec.token_totals([])["limit_snapshot"], NOT_MEASURED)


if __name__ == "__main__":
    unittest.main()


class RoutineAnnotationTest(SessionCase):
    """#457: a session merged as routine work outside the reserved paths says so in the record; no other merge does."""
    def summary(self, **fields):
        n = self.issue()
        c.update_report(n, dict({"verdict": "accepted", "improved": "true", "merged": "true"}, **fields))
        return rec.session_summary(c.issue(n))

    def test_a_routine_merge_carries_the_annotation_and_improved(self):
        s = self.summary(detail=owner_gate.ROUTINE)
        self.assertEqual((s["annotation"], s["improved"]), (owner_gate.ROUTINE, True))

    def test_a_merge_judged_by_a_script_or_accepted_by_the_owner_has_none(self):
        self.assertIsNone(self.summary(detail="score 0.9 beats 0.8")["annotation"])
        self.assertIsNone(self.summary()["annotation"])

    def test_routine_merges_are_progress_for_the_no_progress_counter(self):
        import iteration as it
        lines = [{"improved": False}, {"improved": True}, {"improved": False}, {"improved": False}]
        self.assertEqual(it.no_progress(lines), 2)

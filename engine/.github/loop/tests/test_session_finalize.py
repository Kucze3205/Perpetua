"""Session finalization, retries, parked sessions and published outputs."""
import json
import os
import subprocess
import sys
import types
import unittest
from datetime import timedelta
from unittest.mock import patch

import fakes
from fakes import common as c
import check_results
import closing
import executor_boundary
import release_assets
import session_finalize
import session_start
import watchdog
import session_reports as reports
from session_fixtures import SessionCase


class EpilogueTest(SessionCase):
    def limit_result(self):
        return {"type": "result", "is_error": True, "result": "You've hit your session limit · resets 7:20am (UTC)"}

    def test_a_subscription_limit_parks_the_session_and_starts_the_clock(self):
        n = self.issue()
        self.hub.limit = (True, c.now() + timedelta(hours=2))
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["attempts"]), ("paused", "1"))
        self.assertIn("resume_after", f)
        self.assertIn("blocked:rate-limit", self.hub.issues[n]["_labels"])
        self.assertEqual(self.hub.issues[n]["state"], "open")
        self.assertIn(("resume.yml", {"issue": n}), self.hub.dispatched)

    def test_resume_sleeps_to_the_date_and_launches(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        c.update_report(n, {"resume_after": c.iso(c.now() + timedelta(seconds=90))})
        slept = []
        saved = watchdog.time
        watchdog.time = types.SimpleNamespace(sleep=slept.append, time=saved.time)
        self.hub.finish_runs()
        c.LAUNCHED.clear()
        try:
            watchdog.resume(n)
        finally:
            watchdog.time = saved
        self.assertEqual(len(slept), 1)
        self.assertTrue(0 < slept[0] <= 90)
        self.assertEqual(self.hub.dispatched[-1], ("session.yml", {"issue": n, "role": "worker"}))

    def test_the_watchdog_resumes_a_park_that_is_due(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        c.update_report(n, {"resume_after": "2020-01-01T00:00:00Z"})
        self.hub.finish_runs()
        c.LAUNCHED.clear()
        watchdog.watch_parked()
        self.assertEqual(self.hub.dispatched[-1][1]["issue"], n)

    def limit_without_time(self):
        n = self.issue()
        self.hub.limit = (True, None)
        self.w.session(n, report=False, exit_code="1", result={"type": "result", "is_error": True, "result": "You've hit your session limit"})
        return n

    def test_a_limit_without_a_reset_time_parks_without_a_clock(self):
        n = self.limit_without_time()
        f = self.hub.report(n)
        self.assertEqual(f["status"], "paused")
        self.assertNotIn("resume_after", f)
        self.assertIn("blocked:rate-limit", self.hub.issues[n]["_labels"])
        self.assertNotIn(("resume.yml", {"issue": n}), self.hub.dispatched)

    def test_a_park_without_a_time_resumes_once_when_the_probe_says_free(self):
        n = self.limit_without_time()
        self.hub.finish_runs()
        c.LAUNCHED.clear()
        before = len(self.hub.dispatched)
        with patch.object(watchdog.session_provider.claude_provider, "probe_limit", return_value=(True, None)):
            watchdog.watch_parked()
        self.assertEqual(len(self.hub.dispatched), before)         # still limited: no resume
        self.assertTrue(watchdog.commitments())                    # and the loop is still waiting for it
        with patch.object(watchdog.session_provider.claude_provider, "probe_limit", return_value=(False, None)):
            watchdog.watch_parked()
        self.assertEqual([d for d in self.hub.dispatched[before:] if d[0] == "session.yml"], [("session.yml", {"issue": n, "role": "worker"})])

    def test_a_probe_that_learns_the_reset_sets_the_clock_instead(self):
        n = self.limit_without_time()
        reset = c.now() + timedelta(hours=2)
        before = len(self.hub.dispatched)
        with patch.object(watchdog.session_provider.claude_provider, "probe_limit", return_value=(True, reset)):
            watchdog.watch_parked()
        self.assertEqual(self.hub.report(n)["resume_after"], c.iso(reset))
        self.assertEqual(self.hub.dispatched[before:], [("resume.yml", {"issue": n})])

    def test_a_park_with_a_time_in_the_future_is_not_probed_or_resumed(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        c.update_report(n, {"resume_after": c.iso(c.now() + timedelta(hours=3))})
        before = len(self.hub.dispatched)
        with patch.object(watchdog.session_provider.claude_provider, "probe_limit", side_effect=AssertionError("probed")):
            watchdog.watch_parked()
        self.assertEqual(len(self.hub.dispatched), before)

    def test_the_parked_time_is_accounted_for_on_the_next_run(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        c.update_report(n, {"paused_at": "2020-01-01T00:00:00Z"})
        self.w.session(n, files={"src/a.txt": "A"})
        self.assertGreater(int(self.hub.report(n)["parked_s"]), 10**8)

    def park_again(self, n, **fields):
        c.update_report(n, fields)
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        return self.hub.report(n)

    def outages(self):
        return [x for x in self.hub.issues.values() if x.get("title", "").startswith("OUTAGE:")]

    def test_k_resumes_that_use_the_agent_without_progress_open_an_outage(self):
        n = self.issue()
        session_start.resolve(n)
        for _ in range(3):                  # the original run, then two resumes
            self.assertEqual(self.park_again(n)["status"], "paused")
        self.assertEqual(self.outages(), [])
        self.assertEqual(self.park_again(n)["status"], "crashed")      # the third resume
        self.assertEqual(self.hub.issues[n]["state"], "closed")
        self.assertEqual(len(self.outages()), 1)

    def test_waiting_for_a_reset_without_using_the_agent_does_not_trip_the_breaker(self):
        n = self.issue()
        session_start.resolve(n)
        with patch.object(session_finalize, "read_int", lambda path: None):
            for _ in range(5):
                f = self.park_again(n, resume_after="2020-01-01T00:00:00Z")
        self.assertEqual((f["status"], f["attempts"], f["idle_resumes"]), ("paused", "5", "0"))
        self.assertEqual(self.outages(), [])

    def test_the_original_run_parking_is_not_a_resume(self):
        n = self.issue()
        session_start.resolve(n)
        self.assertEqual(self.park_again(n)["idle_resumes"], "0")
        self.assertEqual(self.park_again(n)["idle_resumes"], "1")

    def test_turns_are_progress(self):
        n = self.issue()
        session_start.resolve(n)
        self.park_again(n)
        result = dict(self.limit_result(), num_turns=3)
        c.update_report(n, {"idle_resumes": 2})
        self.w.session(n, report=False, exit_code="1", result=result)
        self.assertEqual(self.hub.report(n)["idle_resumes"], "0")

    def test_progress_between_resumes_resets_the_breaker(self):
        n = self.issue()
        session_start.resolve(n)
        self.park_again(n)
        f = self.park_again(n, idle_resumes=2, head="0" * 40)      # the branch head moved since the last park
        self.assertEqual((f["status"], f["idle_resumes"]), ("paused", "0"))

    def test_parking_commits_nothing_and_the_final_state_is_frozen_once(self):
        n = self.issue()
        session_start.resolve(n)
        count = lambda: subprocess.run(["git", "rev-list", "--count", "main"], cwd=self.w.origin,
                                       capture_output=True, text=True).stdout
        before = count()
        self.park_again(n)
        self.park_again(n)
        self.assertEqual(count(), before)
        self.assertEqual(reports.source_records(n), [])
        self.w.session(n, files={"src/a.txt": "A"})
        self.assertEqual(len(reports.source_records(n)), 1)

    def resume(self, n, when, **kw):
        """A run of session n that starts from its branch (a resume), admitted at `when`."""
        with patch.object(executor_boundary, "now", return_value=when):
            self.w.session(n, base="origin/task/%s" % n, **kw)
        return self.hub.report(n)

    def origin(self, *args):
        return subprocess.run(["git", *args], cwd=self.w.origin, capture_output=True, text=True).stdout.strip()

    def test_resumes_without_changes_leave_the_branch_and_trip_the_breaker_despite_other_dates(self):
        n = self.issue()
        session_start.resolve(n)
        with patch.object(executor_boundary, "now", return_value=1764590000):
            self.w.session(n, files={"src/a.txt": "A"}, report=False, exit_code="1", result=self.limit_result())
        first = self.origin("rev-parse", "task/%s" % n)

        for k in range(2):                  # two resumes, each admitted later: the branch stays
            f = self.resume(n, 1764590000 + 1000 * (k + 1), report=False, exit_code="1", result=self.limit_result())
            self.assertEqual((f["status"], self.origin("rev-parse", "task/%s" % n)), ("paused", first))
        self.assertEqual(self.outages(), [])
        self.assertEqual(self.resume(n, 1764599999, report=False, exit_code="1", result=self.limit_result())["status"], "crashed")
        self.assertEqual(len(self.outages()), 1)

    def test_the_breaker_judges_the_tree_when_the_branch_was_never_published(self):
        """Output on protected paths never reaches origin: each resume starts from main again, on a fresh runner, and its
        admission is a new commit with a new date, though the files are the same."""
        n = self.issue()
        session_start.resolve(n)
        same = {".github/loop/loop.py": "x"}
        for k in range(4):
            fakes.sh(self.w.loop, "git", "update-ref", "-d", "refs/heads/task/%s" % n)
            with patch.object(executor_boundary, "now", return_value=1764590000 + 1000 * k):
                self.w.session(n, files=same, report=False, exit_code="1", result=self.limit_result())
        self.assertEqual(self.hub.report(n)["status"], "crashed")
        self.assertEqual(len(self.outages()), 1)

    def test_a_session_is_one_commit_on_main_however_often_it_resumes(self):
        n = self.issue()
        session_start.resolve(n)
        self.w.session(n, files={"src/a.txt": "A"}, report=False, exit_code="1", result=self.limit_result())
        self.resume(n, 1764590000, files={"src/b.txt": "B"}, report=False, exit_code="1", result=self.limit_result())
        self.assertEqual(self.origin("rev-list", "--count", "main..task/%s" % n), "1")
        self.hub.issues[n]["title"] = "T, renamed while parked"
        self.assertEqual(self.resume(n, 1764599999, files={"src/c.txt": "C"})["merged"], "true")
        admitted = [s for s in self.origin("log", "--format=%s", "main").splitlines() if s.startswith("worker #%s:" % n)]
        self.assertEqual(len(admitted), 1)
        self.assertEqual(self.origin("log", "-1", "--format=%at", "--grep", "^worker #%s:" % n, "main"), "1764599999")
        self.assertEqual([self.w.origin_file("src/%s.txt" % x) for x in "abc"], ["A", "B", "C"])

    def test_an_output_without_changes_leaves_no_commit_on_main(self):
        n = self.issue()
        self.w.session(n)
        self.assertEqual(self.hub.report(n)["merged"], "false")
        self.assertEqual(self.origin("log", "--format=%s", "--grep", "^worker #%s:" % n, "main"), "")

    def test_a_death_without_a_report_is_a_crash_with_its_cause(self):
        n = self.issue()
        self.w.session(n, report=False, exit_code="124", result={"type": "result", "is_error": False})
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["cause"]), ("crashed", "exit=124"))

    def test_usage_timing_and_labels_are_recorded_by_the_engine(self):
        n = self.issue()
        self.w.session(n, files={"src/a.txt": "A"})
        f = self.hub.report(n)
        self.assertEqual((f["tokens_in"], f["tokens_out"], f["cache_read"], f["cache_write"], f["turns"]), ("100", "50", "10", "5", "7"))
        self.assertEqual((f["provider"], f["model"], f["effort"], f["branch"], f["iteration"]), ("claude", "m1", "high", "task/%s" % n, "1"))
        self.assertTrue(25 <= int(f["agent_s"]) <= 35)
        self.assertTrue(int(f["total_s"]) >= 45)
        self.assertEqual(json.loads(f["models"])["m1"]["out"], 50)

    def test_an_agent_cannot_forge_what_the_engine_owns(self):
        n = self.issue()
        self.w.session(n, files={"src/a.txt": "BAD"}, yaml="verdict: accepted\nmerged: true\nimproved: true\n")
        f = self.hub.report(n)
        self.assertEqual((f["verdict"], f["merged"]), ("rejected", "false"))

    def test_a_failed_verification_runs_the_issue_again_and_a_fix_is_done(self):
        n = self.issue(body="## Goal\nx\n## Verification\n`test -f src/b.txt`\n")
        self.w.session(n, files={"src/a.txt": "A"})
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["verification"], f["fixes"], self.hub.issues[n]["state"]), ("partial", "fail", "1", "open"))
        self.assertIn("Correction round 1 of 2", self.hub.prose(n))
        self.assertEqual([i["issue"] for w, i in self.hub.dispatched if w == "session.yml"].count(n), 1)
        self.w.session(n, files={"src/b.txt": "B"})
        self.assertEqual(self.hub.report(n)["status"], "done")

    def test_a_verification_that_keeps_failing_ends_partial_after_two_correction_rounds(self):
        n = self.issue(body="## Goal\nx\n## Verification\n`exit 3`\n")
        rounds = []
        for k in (1, 2, 3):
            self.w.session(n, files={"src/a%s.txt" % k: "A"})
            f = self.hub.report(n)
            rounds.append((self.hub.issues[n]["state"], f.get("fixes"), f["status"], f["verification"]))
        self.assertEqual(rounds, [("open", "1", "partial", "fail"), ("open", "2", "partial", "fail"), ("closed", "2", "partial", "fail")])
        self.assertIsNone(self.w.origin_file("src/a1.txt"))
        self.assertTrue(self.w.origin_has_ref("refs/tags/iter/0001/%s" % n))
        self.assertFalse(self.w.origin_has_ref("refs/heads/task/%s" % n))

    def test_a_passing_verification_runs_in_the_candidate_tree(self):
        n = self.issue(body="## Goal\nx\n## Verification\n`test -f src/a.txt`\n")
        self.w.session(n, files={"src/a.txt": "A"})
        self.assertEqual(self.hub.report(n)["status"], "done")
        self.assertIn("verification for #%s" % n, self.hub.checked)          # without the token, in "Check the results"

    def test_a_refused_merge_ends_blocked(self):
        n = self.issue()
        self.w.session(n, files={".github/loop/loop.py": "x"})
        self.assertEqual(self.hub.report(n)["status"], "blocked")
        self.assertEqual(self.hub.report(n)["merged"], "false")
        self.assertIn("protected paths", self.hub.prose(n))
        self.assertFalse(self.w.origin_has_ref("refs/heads/task/%s" % n))        # GitHub would refuse the push of a workflow file anyway

    def test_a_conflict_ends_the_session_partial_without_running_it_again(self):
        self.w.push_main({"src/a.txt": "base\n"}, "base")
        n = self.issue()
        c.sync_main()
        self.w.before_finalize = lambda: self.w.push_main({"src/a.txt": "theirs\n"}, "theirs change")
        self.w.session(n, files={"src/a.txt": "mine\n"})
        self.assertEqual((self.hub.report(n)["status"], self.hub.report(n)["merged"]), ("partial", "false"))
        self.assertIn("src/a.txt", self.hub.prose(n))
        self.assertIn("theirs change", self.hub.prose(n))
        self.assertNotIn("conflicts", self.hub.report(n))
        self.assertTrue(self.w.origin_has_ref("refs/tags/iter/0001/%s" % n))        # as any unmerged work: the branch stays reachable as a tag
        self.assertNotIn("conflict", self.hub.issues[n]["_labels"])
        self.assertEqual([i["issue"] for w, i in self.hub.dispatched if w == "session.yml"].count(n), 0)

    def test_unfinished_work_does_not_merge_but_leaves_its_journal(self):
        n = self.issue("orchestrator")
        self.w.session(n, status="blocked", files={"journal/0001.md": "state"}, report_extra="## What next\n- x\n")
        self.assertEqual(self.w.origin_file("journal/0001.md"), "state")

    def test_a_successor_continues_from_the_branch_and_inherits_the_edges(self):
        n = self.issue(labels=["model:opus"])
        after = self.issue("worker", title="After")
        self.hub.add_blocker(after, n)
        self.w.session(n, status="partial", files={"src/a.txt": "half"}, report_extra="## What next\n- go on\n\n## Successor\ntitle: Part two\nbody: finish it\n")
        succ = max(x for x in self.hub.issues if "generation:1" in self.hub.issues[x]["_labels"])     # the iteration start comes after it
        s = self.hub.issues[succ]
        self.assertEqual(s["title"], "Part two")
        self.assertIn("generation:1", s["_labels"])
        self.assertIn("model:opus", s["_labels"])
        self.assertIn("<!-- start-branch: task/%s -->" % n, s["body"])
        self.assertIn((after, succ), self.hub.deps)                                  # what waited for the parent waits for the successor
        self.assertEqual(self.hub.issues[after]["state"], "open")
        self.assertEqual(self.hub.issues[n]["state"], "closed")
        self.assertIn(succ, [int(i["issue"]) for w, i in self.hub.dispatched if w == "session.yml"])

    def test_the_third_generation_does_not_delegate(self):
        n = self.issue(labels=["generation:3"])
        self.w.session(n, status="partial", report_extra="## What next\n- x\n\n## Successor\ntitle: More\nbody: x\n")
        self.assertNotIn("More", [x["title"] for x in self.hub.issues.values()])

    def test_a_producer_that_did_not_deliver_stops_its_consumers(self):
        a, b, d = self.issue(), self.issue(title="B"), self.issue(title="D")
        self.hub.add_blocker(b, a)
        self.hub.add_blocker(d, b)
        self.w.session(a, status="blocked", report_extra="## What next\n- x\n")
        self.assertEqual(self.hub.report(b)["status"], "blocked")
        self.assertEqual(self.hub.report(d)["status"], "blocked")                    # the cascade
        self.assertEqual(self.hub.issues[d]["state"], "closed")

    def test_a_script_role_is_judged_by_its_exit_code(self):
        n = self.issue("rule")
        self.w.session(n, report=False, exit_code="0", result={})
        self.assertEqual(self.hub.report(n)["status"], "done")
        m = self.issue("rule")
        self.w.session(m, report=False, exit_code="3", result={})
        self.assertEqual((self.hub.report(m)["status"], self.hub.report(m)["cause"]), ("crashed", "exit=3"))

    def test_large_outputs_become_release_assets_with_a_manifest(self):
        n = self.issue()
        self.w.session(n, files={"src/a.txt": "A"}, session_files={"artifacts/weights.bin": "binary", "artifacts/bad name.bin": "x"})
        self.assertTrue(any(a[:2] == ("release", "upload") and a[3].endswith("%s-weights.bin" % n) for a in self.hub.gh_calls))
        self.assertFalse(any("bad name" in " ".join(a) for a in self.hub.gh_calls))
        self.assertIn("- artifact: weights.bin | release: iter-0001/%s-weights.bin | size: 6 |" % n, self.hub.prose(n))
        self.assertEqual(self.hub.report(n)["artifacts"], "1")

    def test_inputs_of_a_task_are_downloaded_by_the_engine_not_the_agent(self):
        n = self.issue()
        self.w.session(n, files={"src/a.txt": "A"}, session_files={"artifacts/weights.bin": "binary"})
        m = self.issue(body='## Goal\nx\n<!-- inputs: %s -->\n' % json.dumps([{"issue": n, "name": "weights.bin"}]))
        d = os.path.join(self.w.tmp, "inputs")
        release_assets.fetch_inputs(self.hub.issues[m]["body"], d)
        self.assertTrue(any(a[:2] == ("release", "download") and a[2] == "iter-0001" and "%s-weights.bin" % n in a for a in self.hub.gh_calls))

    def test_the_branch_of_work_that_did_not_merge_is_tagged(self):
        n = self.issue()
        self.w.session(n, files={"src/a.txt": "BAD"})
        self.assertTrue(self.w.origin_has_ref("refs/tags/iter/0001/%s" % n))

    def test_policy_fix_rounds_end_the_correction_rounds(self):
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "limits:\n  fix_rounds: 0\n"}, "policy tunes the limits")
        c.sync_main()
        n = self.issue(body="## Goal\nx\n## Verification\n`test -f src/b.txt`\n")
        self.w.session(n, files={"src/a.txt": "A"})
        self.assertNotIn("Correction round", self.hub.prose(n))

    def test_policy_may_allow_a_fourth_generation_and_more_fix_rounds(self):
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "limits:\n  successor_generations: 4\n"}, "policy tunes the limits")
        c.sync_main()
        n = self.issue(labels=["generation:3"])
        self.w.session(n, status="partial", report_extra="## What next\n- x\n\n## Successor\ntitle: More\nbody: x\n")
        self.assertIn("More", [x["title"] for x in self.hub.issues.values()])

    def test_policy_values_above_the_kernel_caps_are_clamped(self):
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "limits:\n  fix_rounds: 99\n  successor_generations: 99\n"
                          "  merge_conflict_retries: -4\n  backoff_hours: [1, 500]\n"}, "policy tunes the limits")
        c.sync_main()
        self.assertEqual(c.limits(), {"fix_rounds": 5, "successor_generations": 5})

    def test_a_verification_job_that_returns_nothing_costs_no_fix_round(self):
        n = self.issue(body="## Goal\nx\n## Verification\n`true`\n")
        self.w.before_finalize = lambda: setattr(self.hub, "tokenless_fault", "no-artifact")     # after staging, which runs the state script
        with self.assertRaises(check_results.TokenlessUnavailable):          # the run goes red; the session stays for the watchdog
            self.w.session(n, files={"src/a.txt": "A"})
        f = self.hub.report(n)
        self.assertNotIn("fixes", f)
        self.assertNotIn("verification", f)
        self.assertEqual(self.hub.issues[n]["state"], "open")

    def test_a_close_that_fails_keeps_the_labels_a_retry_looks_for(self):
        n = self.issue(labels=["blocked:rate-limit"])

        def refused(*a, **k):
            raise SystemExit("#%s stays open: HTTP 502" % n)
        self.hub.close_issue = refused
        c.close_issue = refused
        with self.assertRaises(SystemExit):
            closing.close_out(n, self.hub.issue(n), "crashed", {}, "x")
        self.assertIn("blocked:rate-limit", self.hub.issues[n]["_labels"])

    def test_a_verification_that_fails_still_costs_a_fix_round(self):
        n = self.issue(body="## Goal\nx\n## Verification\n`false`\n")
        self.w.session(n, files={"src/a.txt": "A"})
        self.assertEqual((self.hub.report(n)["verification"], self.hub.report(n)["fixes"]), ("fail", "1"))

    def test_the_clock_of_a_park_is_the_probes_not_the_sessions(self):
        n = self.issue()
        reset = c.now() + timedelta(hours=3)
        self.hub.limit = (True, reset)
        self.w.session(n, report=False, exit_code="1", result=dict(self.limit_result(), resets_at=4102444800))
        self.assertEqual(self.hub.report(n)["resume_after"], c.iso(reset))

    def test_a_forged_limit_does_not_park_the_loop_unless_the_probe_confirms_it(self):
        n = self.issue()
        self.hub.limit = (False, None)
        self.w.session(n, report=False, exit_code="1", result=self.limit_result())
        self.assertEqual(self.hub.report(n)["status"], "crashed")
        self.assertNotIn("blocked:rate-limit", self.hub.issues[n]["_labels"])
        self.assertNotIn(("resume.yml", {"issue": n}), self.hub.dispatched)

if __name__ == "__main__":
    unittest.main()

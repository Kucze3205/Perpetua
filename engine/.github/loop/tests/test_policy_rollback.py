"""The rollback of `policy/` never goes back past the last engine update, and its target must pass the policy check."""
import unittest

import fakes
from fakes import common as c, iteration as it
import iteration_start as start
import owner_requests as requests
import policy_hold
import policy_rollback
from flow_fixtures import Flow

OLD_FIELD = fakes.POLICY_PARAMS + "context:\n  history_bytes: 4000\n"      # a field an engine update stopped reading (#401)


class RollbackCase(Flow):
    def setUp(self):
        super().setUp()
        fakes.sh(self.w.loop, "git", "tag", "-f", "setup-baseline")

    def close_iteration_zero(self, params):
        """Iteration 0 closes with `params` in `policy/params.yml`: its state is the last good one."""
        self.w.push_main({"policy/params.yml": params}, "what a Policymaker session merged")
        with self.past_the_check():
            start.start_iteration()
        self.finish(0)
        self.assertEqual(self.record(0)["status"], "closed")

    def engine_update(self, files):
        """An engine update published on the default branch, leaving its mark as the update procedure does."""
        self.w.push_main(dict(files, ENGINE_VERSION="1.1.0\n"),"Perpetua engine update 1.0.0 -> 1.1.0")
        c.sync_main()
        fakes.sh(self.w.loop, "git", "tag", "-f", policy_rollback.MARK)

    def break_policy(self):
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "efforts: [low]\n"}, "the Policymaker breaks it")

    def notices(self):
        return [x for x in self.hub.issues.values() if x["title"] == "policy/ rolled back"]

    def holds(self):
        return [x for x in requests.open_requests()
                if (c.marker(x["body"], "request-ref") or "").startswith(policy_rollback.REF)]


class BoundaryTest(RollbackCase):
    def test_a_field_an_engine_update_removed_does_not_come_back(self):
        self.close_iteration_zero(OLD_FIELD)
        self.engine_update({"policy/params.yml": fakes.POLICY_PARAMS})        # its repair removed the field
        self.break_policy()
        self.assertTrue(it.revert_policy("two Policymaker sessions in a row did not end done"))
        self.assertEqual(self.w.origin_file("policy/params.yml"), fakes.POLICY_PARAMS)
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(self.holds(), [])

    def test_an_iteration_closed_after_the_update_is_the_target_as_before(self):
        self.engine_update({"policy/params.yml": fakes.POLICY_PARAMS})
        self.close_iteration_zero(fakes.POLICY_PARAMS + "efforts: [low, medium]\n")
        self.break_policy()
        self.assertTrue(it.revert_policy("test"))
        self.assertIn("efforts: [low, medium]", self.w.origin_file("policy/params.yml"))
        (note,) = self.notices()
        self.assertIn("Nothing is blocked", note["body"])

    def test_without_a_closed_iteration_the_update_is_the_target_not_the_setup_baseline(self):
        self.engine_update({"policy/params.yml": fakes.POLICY_PARAMS + "efforts: [high]\n"})
        self.break_policy()
        self.assertTrue(it.revert_policy("test"))
        self.assertIn("efforts: [high]", self.w.origin_file("policy/params.yml"))

    def test_a_loop_without_the_mark_goes_back_to_the_setup_baseline_as_before(self):
        good = self.w.origin_file("policy/params.yml")
        self.break_policy()
        self.assertTrue(it.revert_policy("test"))
        self.assertEqual(self.w.origin_file("policy/params.yml"), good)

    def test_a_loop_without_the_mark_does_not_go_back_past_a_moved_setup_baseline(self):
        self.close_iteration_zero(OLD_FIELD)
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS}, "an older engine update, the baseline moved with it")
        c.sync_main()
        fakes.sh(self.w.loop, "git", "tag", "-f", "setup-baseline")
        self.break_policy()
        self.assertTrue(it.revert_policy("test"))
        self.assertEqual(self.w.origin_file("policy/params.yml"), fakes.POLICY_PARAMS)


class TargetCheckTest(RollbackCase):
    def failed_rollback(self):
        """The last good state holds a field the engine does not read; a rollback to it is refused."""
        self.close_iteration_zero(OLD_FIELD)
        self.break_policy()
        c.sync_main()
        before = c.head()
        self.assertFalse(it.revert_policy("the shaper failed"))
        c.sync_main()
        self.assertEqual(c.head(), before)                                  # nothing changed on main

    def test_a_target_that_fails_the_check_changes_nothing_and_asks_the_owner_once(self):
        self.failed_rollback()
        (hold,) = self.holds()
        self.assertIn("`context.history_bytes`", hold["body"])
        self.assertIn("the shaper failed", hold["body"])
        self.assertEqual(self.notices(), [])
        self.assertFalse(it.revert_policy("again"))
        self.assertEqual(len(self.holds()), 1)

    def test_iterations_do_not_start_until_the_policy_is_fixed_then_the_request_closes(self):
        self.failed_rollback()
        (hold,) = self.holds()
        start.start_iteration()
        start.start_iteration()
        self.assertIsNone(self.open_iteration())
        self.assertEqual(len(self.holds()), 1)
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS}, "the owner fixes policy/")
        start.start_iteration()
        self.assertEqual(self.holds(), [])
        self.assertEqual(c.issue(hold["number"])["state"], "closed")
        self.assertIsNotNone(self.open_iteration())

    def test_a_fix_that_still_fails_the_check_leaves_one_request_the_starts_own(self):
        self.failed_rollback()
        (hold,) = self.holds()
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "limts:\n  fix_rounds: 2\n"}, "the owner's fix, with a typo")
        start.start_iteration()
        self.assertIsNone(self.open_iteration())
        self.assertEqual(c.issue(hold["number"])["state"], "closed")
        (left,) = requests.open_requests()                                 # the start's own hold, on the policy as it is
        self.assertEqual(c.marker(left["body"], "request-ref"), policy_hold.REF)

    def test_the_owner_closing_the_request_lets_the_iterations_start_on_the_current_policy(self):
        self.failed_rollback()
        (hold,) = self.holds()
        self.hub.close_issue(hold["number"], "completed")
        start.start_iteration()
        self.assertIsNotNone(self.open_iteration())


if __name__ == "__main__":
    unittest.main()

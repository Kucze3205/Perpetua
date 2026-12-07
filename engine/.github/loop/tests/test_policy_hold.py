"""The start of an iteration runs the policy check: a policy the engine cannot work with holds the iterations and calls the owner."""
import unittest

import fakes
from fakes import common as c, iteration as it
import iteration_start as start
import owner_requests as requests
import policy_hold
from flow_fixtures import Flow

TYPO = fakes.POLICY_PARAMS + "limts:\n  fix_rounds: 2\n"


class HoldCase(Flow):
    def holds(self):
        return [x for x in requests.open_requests() if c.marker(x["body"], "request-ref") == policy_hold.REF]

    def push_policy(self, params):
        self.w.push_main({"policy/params.yml": params}, "the owner edits params.yml")


class StartChecksPolicyTest(HoldCase):
    def test_a_policy_the_engine_cannot_read_opens_one_request_and_no_iteration(self):
        self.push_policy(TYPO)
        start.start_iteration()
        self.assertIsNone(self.open_iteration())
        (hold,) = self.holds()
        self.assertIn("`limts.fix_rounds`", hold["body"])
        self.assertIn("policy/params.yml", hold["body"])
        start.start_iteration()
        start.start_iteration()
        self.assertEqual(len(self.holds()), 1)
        self.assertIsNone(self.open_iteration())

    def test_after_the_fix_the_next_start_closes_the_request_and_opens_the_iteration(self):
        self.push_policy(TYPO)
        start.start_iteration()
        (hold,) = self.holds()
        self.push_policy(fakes.POLICY_PARAMS)
        start.start_iteration()
        self.assertEqual(self.holds(), [])
        self.assertEqual(c.issue(hold["number"])["state"], "closed")
        self.assertIsNotNone(self.open_iteration())

    def test_a_policy_that_passes_starts_as_before_and_opens_no_request(self):
        start.start_iteration()
        self.assertIsNotNone(self.open_iteration())
        self.assertEqual(self.holds(), [])

    def test_a_policy_script_whose_answer_the_engine_would_refuse_holds_the_start_and_rolls_nothing_back(self):
        self.w.push_main({"policy/policymaker-trigger.py": "print('hello')\n"}, "the owner edits the trigger")
        start.start_iteration()
        self.assertIsNone(self.open_iteration())
        (hold,) = self.holds()
        self.assertIn("policymaker-trigger.py", hold["body"])
        self.assertFalse(any(x["title"] == "policy/ rolled back" for x in self.hub.issues.values()))

    def test_a_policy_script_that_never_ran_is_github_failing_and_holds_nothing(self):
        self.hub.check_fault = "no-artifact"
        start.start_iteration()
        self.assertEqual(self.holds(), [])
        self.assertIsNone(self.open_iteration())
        start.start_iteration()                       # the next start is as if nothing happened
        self.assertIsNotNone(self.open_iteration())


class HoldTest(HoldCase):
    def test_a_hold_is_one_request_per_ref_and_a_release_closes_it(self):
        n = policy_hold.hold("rollback-abc", "Rolled back", ["a reason"], "do this")
        self.assertEqual(policy_hold.hold("rollback-abc", "Rolled back", ["a reason"], "do this"), n)
        self.assertEqual(len(requests.open_requests()), 1)
        policy_hold.release("rollback-abc")
        self.assertEqual(requests.open_requests(), [])


if __name__ == "__main__":
    unittest.main()

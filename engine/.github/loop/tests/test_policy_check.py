"""The policy check: does this `policy/` work with this engine. One check, its rules pluggable, run on any tree."""
import os
import unittest
from unittest import mock

import fakes
from fakes import ENGINE, common as c
import merge
import policy_check
from session_fixtures import LayeredSessionCase


class PolicyCheckCase(unittest.TestCase):
    def setUp(self):
        self.w = fakes.worker_world()

    def tearDown(self):
        self.w.close()

    def with_params(self, text):
        self.w.write(self.w.loop, "policy/params.yml", text)
        return policy_check.reasons(self.w.loop)


class UnknownParamsTest(PolicyCheckCase):
    def test_a_policy_with_only_known_fields_passes(self):
        self.assertEqual(policy_check.reasons(self.w.loop), [])

    def test_a_field_the_engine_does_not_read_is_refused_by_name(self):
        reasons = self.with_params(fakes.POLICY_PARAMS + "context:\n  foo: 1\n")
        self.assertEqual(len(reasons), 1)
        self.assertIn("`context.foo`", reasons[0])
        reasons = self.with_params(fakes.POLICY_PARAMS + "ceilings:\n  foo: 1\n")
        self.assertEqual(len(reasons), 1)
        self.assertIn("`ceilings.foo`", reasons[0])
        self.assertIn("not read by the engine", reasons[0])

    def test_the_template_the_engine_ships_passes_and_merge_conflict_retries_does_not(self):
        with open(os.path.join(ENGINE, "policy", "params.yml"), encoding="utf-8") as fh:
            template = fh.read().replace("shaper: null", "shaper: orchestrator")
        self.assertEqual(self.with_params(template), [])
        reasons = self.with_params(template.replace("  fix_rounds: 2", "  merge_conflict_retries: 3\n  fix_rounds: 2"))
        self.assertEqual(len(reasons), 1)
        self.assertIn("`limits.merge_conflict_retries`", reasons[0])

    def test_known_fields_come_from_the_engine_defaults_and_alias_keys_are_free(self):
        self.assertEqual(self.with_params(fakes.POLICY_PARAMS + "owner_gate:\n  reserved_paths: [src/]\n"
                                          "models:\n  fast: {provider: claude, model: claude-haiku-5-5}\n  any: x\n"), [])
        self.assertTrue(self.with_params(fakes.POLICY_PARAMS + "new_knob: 1\n"))
        with mock.patch.dict(c.PARAMS_DEFAULTS, new_knob=None):
            self.assertEqual(self.with_params(fakes.POLICY_PARAMS + "new_knob: 1\n"), [])

    def test_a_params_file_that_is_not_a_mapping_cannot_be_read(self):
        with self.assertRaisesRegex(ValueError, "must be a mapping"):
            self.with_params("- a\n- b\n")


class FixTest(PolicyCheckCase):
    PARAMS = ("shaper: orchestrator\n"
              "limits:\n"
              "  # how many fix rounds\n"
              "  fix_rounds: 2\n"
              "  merge_conflict_retries: 3   # gone\n"
              "  other_cap: 5\n"
              "# trailing note\n"
              "cadence:\n"
              "  old_knob: 1\n")

    def params(self):
        with open(os.path.join(self.w.loop, "policy", "params.yml"), encoding="utf-8") as fh:
            return fh.read()

    def test_without_fixing_nothing_changes(self):
        self.with_params(self.PARAMS)
        self.assertTrue(policy_check.reasons(self.w.loop))
        self.assertEqual(self.params(), self.PARAMS)

    def test_an_unknown_field_is_removed_and_reported_and_the_rest_of_the_file_is_untouched(self):
        self.with_params(self.PARAMS)
        fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual(reasons, [])
        self.assertEqual([f["field"] for f in fixes], ["limits.merge_conflict_retries", "limits.other_cap", "cadence.old_knob"])
        self.assertEqual(fixes[0]["value"], 3)
        self.assertIn("not read by the engine", fixes[0]["reason"])
        self.assertEqual(fixes[0]["file"], "policy/params.yml")
        self.assertEqual(self.params(), "shaper: orchestrator\nlimits:\n  # how many fix rounds\n  fix_rounds: 2\n# trailing note\n")

    def test_a_section_left_empty_goes_with_its_last_field(self):
        self.with_params("shaper: orchestrator\ncontext:\n  foo: 1\nlimits:\n  fix_rounds: 2\n")
        fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual((reasons, [f["field"] for f in fixes]), ([], ["context.foo"]))
        self.assertEqual(self.params(), "shaper: orchestrator\nlimits:\n  fix_rounds: 2\n")

    def test_a_refusal_no_rule_can_repair_stays_and_is_returned(self):
        self.with_params("shaper: absent\nnew_knob: 1\n")
        fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual([f["field"] for f in fixes], ["new_knob"])
        self.assertEqual(len(reasons), 1)
        self.assertIn("shaper `absent`", reasons[0])
        self.assertEqual(self.params(), "shaper: absent\n")

    def test_a_field_written_in_flow_style_is_left_for_the_owner(self):
        self.with_params("shaper: orchestrator\nlimits: {fix_rounds: 2, extra: 1}\n")
        fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual(fixes, [])
        self.assertIn("`limits.extra`", reasons[0])

    def test_a_rule_can_bring_its_own_repair(self):
        calls = []
        rule = lambda cwd, activation: ["boom"]
        with mock.patch.object(policy_check, "RULES", [rule]), mock.patch.dict(
                policy_check.REPAIRS, {rule: lambda cwd: calls.append(cwd) or [{"field": "x"}]}):
            fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual((calls, fixes, reasons), ([self.w.loop], [{"field": "x"}], ["boom"]))


class RulesTest(PolicyCheckCase):
    def test_the_shaper_and_layer_rules_are_part_of_the_check(self):
        self.assertIn("shaper `absent` has no execution profile",
                      self.with_params(fakes.POLICY_PARAMS.replace("orchestrator", "absent")))
        self.w.write(self.w.loop, "policy/roles/worker/SKILL.md", "a second copy")
        self.assertIn("policy/layer-rules.py: role `worker` has a skill in the wrong or both layers",
                      policy_check.reasons(self.w.loop))

    def test_a_plugged_rule_reports_on_a_tree_from_history_without_changing_callers(self):
        old = fakes.sh(self.w.loop, "git", "rev-parse", "HEAD")
        self.w.push_main({"policy/params.yml": fakes.POLICY_PARAMS + "criterion: later\n"}, "a later policy")
        c.sync_main()

        def criterion_rule(cwd, activation):
            return ["criterion is `%s`" % c.load_yaml(os.path.join(cwd, "policy/params.yml")).get("criterion", "")]

        with mock.patch.object(policy_check, "RULES", policy_check.RULES + [criterion_rule]):
            with merge.Tree(old) as tree:
                self.assertEqual(policy_check.reasons(tree), ["criterion is ``"])
            self.assertEqual(policy_check.reasons("."), ["criterion is `later`"])


class MergeRefusesTest(LayeredSessionCase):
    def test_a_change_with_an_unknown_params_field_is_refused_with_the_reason(self):
        n = self.issue("policymaker")
        self.w.branch(n, {"policy/params.yml": fakes.POLICY_PARAMS.replace("orchestrator", "worker") + "context:\n  foo: 1\n"})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.assertIn("`context.foo`", result["detail"])
        self.assertNotIn("context", self.w.origin_file("policy/params.yml"))


if __name__ == "__main__":
    unittest.main()

"""The policy check: does this `policy/` work with this engine. One check, its rules pluggable, run on any tree."""
import os
import shutil
import unittest
from unittest import mock

import fakes
from fakes import ENGINE, common as c
import check_results
import iteration as it
import iteration_start as start
import merge
import policy_check
import session_context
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


class ScriptOutputsTest(PolicyCheckCase):
    """The policy scripts run on facts the engine builds; an output the engine would refuse is a reason naming script and field."""

    def script(self, name, printed):
        self.w.write(self.w.loop, "policy/" + name, "import json\nprint(json.dumps(%r))\n" % (printed,))

    def test_the_scripts_the_engine_ships_pass(self):
        self.assertEqual(policy_check.reasons(self.w.loop), [])

    def test_a_trigger_reason_that_is_not_text_is_refused_by_script_and_field(self):
        self.script("policymaker-trigger.py", {"reason": 5})
        self.assertEqual(policy_check.reasons(self.w.loop),
                         ["policy/policymaker-trigger.py: `reason` must be null or a string of 1 to 200 characters"])

    def test_every_script_the_engine_runs_is_checked(self):
        self.script("session-state.py", {"files": {"elsewhere/x.md": "x"}, "loop_state": None})
        self.script("session-startup.py", {"reads": [".session/issue.md"], "prompt": "go"})
        self.script("graph-rules.py", {"errors": "no"})
        reasons = policy_check.reasons(self.w.loop)
        for name, field in (("session-state.py", "`files`"), ("session-startup.py", "budget"), ("graph-rules.py", "`errors`")):
            self.assertTrue(any(r.startswith("policy/" + name) and field in r for r in reasons), (name, reasons))

    def test_a_changed_layer_rules_script_is_checked_beside_the_active_one(self):
        candidate = os.path.join(self.w.tmp, "candidate")
        shutil.copytree(self.w.loop, candidate)
        self.w.write(candidate, "policy/layer-rules.py", 'import json\nprint(json.dumps({"errors": [5]}))\n')
        self.assertEqual(policy_check.reasons(candidate),
                         ["policy/layer-rules.py: `errors` must be a list of up to 20 strings of 1 to 300 characters"])

    def test_the_rule_is_the_one_the_iteration_applies(self):
        self.script("policymaker-trigger.py", {"reason": "due"})
        self.assertEqual(policy_check.reasons(self.w.loop), [])
        self.assertEqual(start.policymaker_due(1), ("due", None))

        def stricter(out):
            raise it.PolicyScriptError("policy/policymaker-trigger.py: `reason` is refused")

        with mock.patch.object(start, "trigger_reason", stricter):
            self.assertEqual(policy_check.reasons(self.w.loop), ["policy/policymaker-trigger.py: `reason` is refused"])
            with self.assertRaisesRegex(it.PolicyScriptError, "`reason` is refused"):
                start.policymaker_due(1)

    def test_the_session_state_rule_is_the_one_staging_applies(self):
        bundle = os.path.join(self.w.tmp, "bundle")
        shutil.copytree(os.path.join(self.w.loop, "policy"), os.path.join(bundle, "policy"))
        facts = {"role": "orchestrator", "state": {}, "outboxes": [], "full": True, "checkout": "", "records": [], "reports": []}
        with mock.patch.object(session_context, "MAX_FILES", 0):
            self.assertTrue(any(r.startswith("policy/session-state.py: `files`") for r in policy_check.reasons(self.w.loop)))
            with self.assertRaisesRegex(it.PolicyScriptError, "session-state.py: `files`"):
                session_context.settle(bundle, facts, os.path.join(self.w.tmp, "staged"))

    def test_while_the_checks_are_planned_a_stand_in_output_is_no_reason(self):
        self.script("policymaker-trigger.py", {"reason": 5})
        with check_results.planning(os.path.join(self.w.tmp, "plan")) as plan:
            self.assertEqual(policy_check.reasons(self.w.loop), [])
        self.assertIn("policy script policymaker-trigger.py", [x["purpose"] for x in plan["checks"]])


class ScriptShaperTest(PolicyCheckCase):
    """A script shaper's command runs on the inputs a shaper gets; its `.session/tasks.json` meets the task-graph rules."""

    def shaper(self, tasks):
        self.w.write(self.w.loop, "execution/profiles.yml",
                     fakes.EXECUTION_PROFILES + 'planner:\n  agent: false\n  command: "python3 execution/plan.py"\n  write: []\n')
        self.w.write(self.w.loop, "policy/params.yml", fakes.POLICY_PARAMS.replace("orchestrator", "planner"))
        write = "" if tasks is None else (
            "json.load(open('.session/loop-state.json'))\njson.load(open('.session/capabilities.json'))\n"
            "json.load(open('.session/history/manifest.json'))\n"
            "open('.session/tasks.json', 'w').write(json.dumps({'tasks': %r}))\n" % (tasks,))
        self.w.write(self.w.loop, "execution/plan.py", "import json\n" + write)
        return policy_check.reasons(self.w.loop)

    def test_a_graph_the_engine_accepts_passes(self):
        self.assertEqual(self.shaper([{"id": "a", "title": "A", "role": "worker", "body": "Do a."}]), [])

    def test_no_task_graph_is_a_reason(self):
        self.assertEqual(self.shaper(None),
                         ["script shaper `planner`: its command exited with 1 or wrote no `.session/tasks.json`"])

    def test_a_graph_the_engine_refuses_is_a_reason(self):
        self.assertEqual(self.shaper([{"id": "a", "title": "A", "role": "nobody", "body": "Do a."}]),
                         ["script shaper `planner`: `.session/tasks.json`: task a: role 'nobody' has no profile"])

    def test_the_check_leaves_the_loop_as_it_was(self):
        issues = len(self.hub_issues())
        self.shaper([{"id": "a", "title": "A", "role": "worker", "body": "Do a."}])
        self.assertEqual(len(self.hub_issues()), issues)
        self.assertFalse(os.path.exists(os.path.join(self.w.loop, ".session")))
        self.assertFalse(os.path.exists(os.path.join(self.w.loop, "iterations")))

    def hub_issues(self):
        return self.w.hub.list_issues("all")


class MergeRefusesTest(LayeredSessionCase):
    def test_a_change_with_an_unknown_params_field_is_refused_with_the_reason(self):
        n = self.issue("policymaker")
        self.w.branch(n, {"policy/params.yml": fakes.POLICY_PARAMS.replace("orchestrator", "worker") + "context:\n  foo: 1\n"})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.assertIn("`context.foo`", result["detail"])
        self.assertNotIn("context", self.w.origin_file("policy/params.yml"))

    def test_a_script_with_output_of_the_wrong_shape_is_refused_with_the_reason_the_check_gives(self):
        n = self.issue("policymaker")
        trigger = 'import json\nprint(json.dumps({"reason": 5}))\n'
        self.w.branch(n, {"policy/policymaker-trigger.py": trigger})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.w.write(self.w.loop, "policy/policymaker-trigger.py", trigger)
        self.assertEqual([result["detail"]], policy_check.reasons(self.w.loop))
        self.assertIn("policy/policymaker-trigger.py: `reason`", result["detail"])


if __name__ == "__main__":
    unittest.main()

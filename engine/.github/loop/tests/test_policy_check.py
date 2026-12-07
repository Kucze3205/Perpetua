"""The policy check: does this `policy/` work with this engine. One check, its rules pluggable, run on any tree."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import fakes
from fakes import ENGINE, common as c
import check_results
import iteration as it
import iteration_start as start
import merge
import policy_check
import provider_models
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
                                          "models:\n  opus: {provider: claude, model: claude-opus-5-5}\n  default: {provider: claude, model: x}\n"
                                          "  fast: {provider: claude, model: claude-haiku-5-5}\n  any: x\n"), [])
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

    def test_the_retired_backoff_hours_is_removed_by_the_update(self):
        self.with_params(chr(10).join(["shaper: orchestrator", "limits:", "  fix_rounds: 2", "  backoff_hours: [1, 5, 24]", ""]))
        fixes, reasons = policy_check.fix(self.w.loop)
        self.assertEqual((reasons, [f["field"] for f in fixes]), ([], ["limits.backoff_hours"]))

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


class ModelMigrationTest(PolicyCheckCase):
    """A loop on the older shape (an alias is a bare model, the Policymaker names a model id) after the update: the same models."""
    OLD = ("shaper: orchestrator\n"
           "policymaker_session:\n"
           "  model: claude-opus-5-5   # the Policymaker\n"
           "  effort: high\n"
           "models:\n"
           "  # the aliases\n"
           "  default: claude-sonnet-5-5\n"
           "  opus: \"claude-opus-5-5\"   # strong\n"
           "  fast: claude-haiku-5-5\n"
           "efforts: [low, medium, high]\n")

    def read(self, path):
        with open(os.path.join(self.w.loop, path), encoding="utf-8") as fh:
            return fh.read()

    def migrate(self, params, engine_yml=None):
        self.w.write(self.w.loop, "policy/params.yml", params)
        if engine_yml is not None:
            self.w.write(self.w.loop, "engine.yml", engine_yml)
        return policy_check.fix(self.w.loop)

    def test_a_bare_model_alias_becomes_a_claude_pair_and_the_policymaker_names_the_alias_of_its_model(self):
        fixes, reasons = self.migrate(self.OLD)
        self.assertEqual(reasons, [])
        self.assertEqual(self.read("policy/params.yml"), self.OLD
                         .replace("claude-opus-5-5   # the Policymaker", "opus   # the Policymaker")
                         .replace("default: claude-sonnet-5-5", "default: {provider: claude, model: claude-sonnet-5-5}")
                         .replace('opus: "claude-opus-5-5"', "opus: {provider: claude, model: claude-opus-5-5}")
                         .replace("fast: claude-haiku-5-5", "fast: {provider: claude, model: claude-haiku-5-5}"))
        self.assertEqual([f["field"] for f in fixes], ["models.default", "models.opus", "models.fast", "policymaker_session.model"])
        self.assertEqual(fixes[3]["value"], "claude-opus-5-5")
        self.assertEqual(fixes[3]["file"], "policy/params.yml")
        self.assertEqual(self.migrate(self.read("policy/params.yml"))[0], [])        # nothing more to do

    def test_a_policymaker_model_no_alias_has_gets_a_new_alias(self):
        params = self.OLD.replace("model: claude-opus-5-5   #", "model: claude-fable-5-2   #")
        fixes, reasons = self.migrate(params)
        self.assertEqual(reasons, [])
        text = self.read("policy/params.yml")
        self.assertIn("  model: claude-fable-5-2   # the Policymaker\n", text)
        self.assertIn("  claude-fable-5-2: {provider: claude, model: claude-fable-5-2}\n", text)
        self.assertEqual(text.count("claude-fable-5-2"), 3)
        self.assertEqual(self.resolved(), "claude-fable-5-2")

    def inside_loop(self, read):
        here = os.getcwd()
        os.chdir(self.w.loop)
        try:
            return read()
        finally:
            os.chdir(here)

    def resolved(self):
        import model_alias
        return self.inside_loop(lambda: model_alias.resolve(c.params()["policymaker_session"]["model"])["model"])

    def test_the_model_of_every_alias_and_of_the_policymaker_stays_the_same(self):
        self.migrate(self.OLD)
        models = self.inside_loop(lambda: c.params()["models"])
        self.assertEqual({k: v["model"] for k, v in models.items()},
                         {"default": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "fast": "claude-haiku-5-5"})
        self.assertEqual(self.resolved(), "claude-opus-5-5")

    def test_the_engine_yml_loses_the_policymakers_model_and_ceilings_and_the_fixes_list_them(self):
        engine_yml = ("# owner\nprotected: [a]\npolicymaker:\n  model: claude-opus-5-5\n  tools: [Read]\n"
                      "policymaker_session_ceilings:          # bounds\n  models: [claude-opus-5-5]\n  max_turns: 150\n"
                      "params:\n  quiet_minutes: null\n")
        fixes, reasons = self.migrate(self.OLD, engine_yml)
        self.assertEqual(reasons, [])
        self.assertEqual(self.read("engine.yml"), "# owner\nprotected: [a]\npolicymaker:\n  tools: [Read]\nparams:\n  quiet_minutes: null\n")
        gone = [(f["file"], f["field"], f["value"]) for f in fixes if f["file"] == "engine.yml"]
        self.assertEqual(gone, [("engine.yml", "policymaker.model", "claude-opus-5-5"),
                                ("engine.yml", "policymaker_session_ceilings", {"models": ["claude-opus-5-5"], "max_turns": 150})])

    def test_a_policymaker_model_set_only_in_the_engine_yml_moves_to_the_params(self):
        params = "shaper: orchestrator\nmodels:\n  default: claude-sonnet-5-5\n  opus: claude-haiku-5-5\n  strong: claude-opus-5-5\n"
        fixes, reasons = self.migrate(params, "policymaker:\n  model: claude-opus-5-5\n")
        self.assertEqual(reasons, [])
        self.assertEqual(self.read("policy/params.yml"),
                         "shaper: orchestrator\nmodels:\n  default: {provider: claude, model: claude-sonnet-5-5}\n"
                         "  opus: {provider: claude, model: claude-haiku-5-5}\n  strong: {provider: claude, model: claude-opus-5-5}\npolicymaker_session:\n  model: strong\n")
        self.assertEqual(self.resolved(), "claude-opus-5-5")

    def test_the_engines_own_default_policymaker_needs_no_params_change(self):
        params = "shaper: orchestrator\n"
        self.migrate(params, "policymaker:\n  model: claude-opus-5-5\n")
        self.assertEqual(self.read("policy/params.yml"), params)
        self.assertEqual(self.resolved(), "claude-opus-5-5")

    def test_an_alias_written_in_flow_style_is_left_for_the_owner(self):
        fixes, reasons = self.migrate("shaper: orchestrator\nmodels: {default: claude-sonnet-5-5, opus: {provider: claude, model: claude-opus-5-5}}\n")
        self.assertEqual(fixes, [])
        self.assertIn("model alias `default`", reasons[0])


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
        self.assertIn("policy check: policy script policymaker-trigger.py", [x["purpose"] for x in plan["checks"]])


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


class ModelAliasesTest(PolicyCheckCase):
    def worker_model(self, alias):
        self.w.write(self.w.loop, "execution/profiles.yml",
                     fakes.EXECUTION_PROFILES.replace("worker:\n", "worker:\n  model: %s\n" % alias, 1))

    def test_a_role_naming_an_alias_the_policy_lacks_is_refused_by_name(self):
        self.worker_model("ghost")
        reasons = policy_check.reasons(self.w.loop)
        self.assertEqual(len(reasons), 1)
        self.assertIn("role `worker`", reasons[0])
        self.assertIn("alias `ghost`", reasons[0])

    def test_an_alias_naming_a_provider_the_loop_lacks_is_refused_where_a_role_uses_it(self):
        self.worker_model("fast")
        reasons = self.with_params(fakes.POLICY_PARAMS.replace("efforts:", "  fast: {provider: codex, model: gpt-6.1-sol}\nefforts:"))
        self.assertEqual(len(reasons), 1)
        self.assertIn("alias `fast`", reasons[0])
        self.assertIn("provider `codex`", reasons[0])

    def test_the_policymaker_session_alias_is_checked(self):
        reasons = self.with_params(fakes.POLICY_PARAMS + "policymaker_session:\n  model: ghost\n")
        self.assertEqual(len(reasons), 1)
        self.assertIn("policymaker_session.model", reasons[0])

    def test_a_tree_whose_models_lack_the_default_alias_is_refused(self):
        reasons = self.with_params(fakes.POLICY_PARAMS.replace("  default:", "  other:"))
        self.assertTrue(any("alias `default`" in r for r in reasons))

    def test_a_policy_without_models_has_the_engines_aliases_as_a_session_does(self):
        self.assertEqual(self.with_params("shaper: orchestrator\n"), [])
        self.assertEqual(c.params()["models"], c.PARAMS["models"])


class ProviderModelsTest(PolicyCheckCase):
    """A provider's list of the models it has now, as the last of its sessions kept it (`provider_models`)."""

    def keep(self, models):
        self.w.write(self.w.loop, provider_models.PATH, json.dumps({"claude": {"models": models, "changed_at": "2030-01-01T00:00:00Z"}}))

    def test_an_alias_on_a_model_outside_its_providers_list_is_refused_where_a_role_uses_it(self):
        self.keep(["claude-opus-5-5", "claude-haiku-4-5"])          # the worker's `default` is claude-sonnet-5-5
        reasons = [r for r in policy_check.reasons(self.w.loop) if r.startswith("role `worker`")]
        self.assertEqual(len(reasons), 1, reasons)
        for named in ("alias `default`", "model `claude-sonnet-5-5`", "provider `claude`", "2030-01-01T00:00:00Z"):
            self.assertIn(named, reasons[0])

    def test_an_alias_on_a_listed_model_passes(self):
        self.keep(["claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual(policy_check.reasons(self.w.loop), [])

    def test_the_listed_ids_pass_the_engines_defaults_and_refuse_an_id_they_lack(self):
        self.keep(list(fakes.CLAUDE_MODEL_IDS))
        self.assertEqual(policy_check.reasons(self.w.loop), [])
        reasons = self.with_params(fakes.POLICY_PARAMS.replace("opus: {provider: claude, model: claude-opus-5-5}",
                                                               "opus: {provider: claude, model: claude-2.1}"))
        self.assertTrue(reasons)                                   # the role and the Policymaker both name `opus`
        for reason in reasons:
            self.assertIn("model `claude-2.1`", reason)
        here = os.getcwd()
        os.chdir(self.w.loop)
        try:
            seen = provider_models.lists()["claude"]["models"]     # what the Policymaker's loop-state.json shows
        finally:
            os.chdir(here)
        self.assertEqual(seen, list(fakes.CLAUDE_MODEL_IDS))

    def test_a_provider_without_a_list_is_not_checked(self):
        self.keep(None)
        self.assertEqual(self.with_params(fakes.POLICY_PARAMS.replace("claude-sonnet-5-5", "claude-ghost-1")), [])

    def test_an_alias_no_role_names_is_not_checked(self):
        self.keep(["claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual(self.with_params(fakes.POLICY_PARAMS.replace("efforts:", "  old: {provider: claude, model: claude-2}\nefforts:")), [])

    def test_the_policymakers_session_check_gives_the_same_reason(self):
        self.keep(["claude-haiku-4-5"])
        result = subprocess.run([sys.executable, os.path.join(fakes.LOOP_DIR, "policy_check.py"), "--session"], cwd=self.w.loop,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("model `claude-sonnet-5-5`", result.stdout)
        self.assertEqual(result.stdout.splitlines(), policy_check.session_reasons(self.w.loop))


class CommandTest(PolicyCheckCase):
    """The command the Policymaker's session runs: the reasons as text lines, exit 0 when the check passes, 1 when it does not."""

    def command(self):
        return subprocess.run([sys.executable, os.path.join(fakes.LOOP_DIR, "policy_check.py"), "--session"], cwd=self.w.loop,
                              capture_output=True, text=True)

    def test_a_passing_tree_exits_zero(self):
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_unreadable_params_file_is_one_refused_line(self):
        self.w.write(self.w.loop, "policy/params.yml", "shaper: [unclosed\n")
        result = self.command()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn("params", result.stdout)

    def test_a_refused_tree_exits_one_and_prints_the_same_reasons_as_the_check(self):
        self.w.write(self.w.loop, "policy/params.yml", fakes.POLICY_PARAMS + "context:\n  foo: 1\n")
        result = self.command()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), policy_check.session_reasons(self.w.loop))
        self.assertIn("`context.foo`", result.stdout)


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


    def test_a_policymaker_change_naming_an_unknown_alias_is_refused_and_not_merged(self):
        n = self.issue("policymaker")
        self.w.branch(n, {"policy/params.yml": fakes.POLICY_PARAMS.replace("orchestrator", "worker")
                          + "policymaker_session:\n  model: ghost\n"})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.assertIn("alias `ghost`", result["detail"])
        self.assertNotIn("ghost", self.w.origin_file("policy/params.yml"))

    def test_a_policymaker_change_moving_a_role_to_a_model_its_provider_does_not_list_is_refused(self):
        self.w.push_main({provider_models.PATH: json.dumps({"claude": {"models": ["claude-sonnet-5-5"], "changed_at": "2030-01-01T00:00:00Z"}})},
                         "a Claude session kept its list")
        c.sync_main()
        n = self.issue("policymaker")
        self.w.branch(n, {"policy/params.yml": fakes.POLICY_PARAMS.replace("orchestrator", "worker") + "policymaker_session:\n  model: opus\n"})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.assertIn("model `claude-opus-5-5`", result["detail"])
        self.assertNotIn("policymaker_session", self.w.origin_file("policy/params.yml"))

    def test_a_policymaker_change_naming_a_claude_model_the_listing_no_longer_has_is_refused_at_the_merge(self):
        self.w.push_main({provider_models.PATH: json.dumps({"claude": {"models": list(fakes.CLAUDE_MODEL_IDS), "changed_at": "2030-01-01T00:00:00Z"}})},
                         "a Claude session kept the list of #440")
        c.sync_main()
        n = self.issue("policymaker")
        params = fakes.POLICY_PARAMS.replace("orchestrator", "worker").replace("efforts:", "  retired: {provider: claude, model: claude-2.1}\nefforts:")
        self.w.branch(n, {"policy/params.yml": params + "policymaker_session:\n  model: retired\n"})
        result = merge.merge_branch(n, "policymaker", self.hub.issue(n), boundary=True)
        self.assertEqual(result["result"], "invalid-resources")
        self.assertIn("model `claude-2.1`", result["detail"])
        self.assertNotIn("policymaker_session", self.w.origin_file("policy/params.yml"))


if __name__ == "__main__":
    unittest.main()

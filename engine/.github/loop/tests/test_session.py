"""Session resolution and staging on real temporary repositories."""
import json
import os
import unittest
from unittest.mock import patch

import fakes
from fakes import common as c, iteration as it
import claude_provider
import session_start
import owner_requests as requests
from session_fixtures import SessionCase, read
import iteration_start as start


class ResolveTest(SessionCase):
    def test_labels_and_limits_decide_the_session(self):
        n = self.issue(labels=["model:opus", "effort:high"], body='## Goal\nx\n<!-- limits: {"timeout_minutes": 30, "max_turns": 20} -->\n')
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["kind"], o["role"], o["model"], o["effort"], o["start"]), ("agent", "worker", "claude-opus-5-5", "high", "main"))
        self.assertEqual(o["provider"], "claude")
        self.assertEqual((o["agent_timeout"], o["max_turns"], o["job_timeout"]), ("30", "20", "180"))     # + 120 gate + 30 epilogue
        self.assertEqual(o["tools"], "Read,Grep,Glob,Write,Edit,Skill")
        self.assertEqual((o["consented"], o["iteration"]), ("false", "0001"))

    def test_defaults_come_from_the_profile_and_the_policy_params(self):
        n = self.issue()
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["model"], o["effort"], o["agent_timeout"], o["max_turns"]), ("claude-sonnet-5-5", "medium", "205", "150"))

    def test_a_task_cannot_exceed_the_ceilings(self):
        n = self.issue(body='<!-- limits: {"timeout_minutes": 9999, "max_turns": 9999} -->\n')
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["agent_timeout"], o["max_turns"]), ("205", "150"))      # 355 - 30 - 120 for the gate

    def test_the_policymaker_session_uses_the_engines_own_profile(self):
        n = self.hub.create_issue("P", "b", labels=["role:policymaker", "loop:iteration 1"])
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["provider"], o["model"], o["effort"], o["max_turns"]), ("claude", "claude-opus-5-5", "high", "150"))

    def params(self, policymaker, aliases=""):
        """The test policy params with more `aliases` (YAML lines) and the Policymaker's session tuning."""
        text = fakes.POLICY_PARAMS.replace("models:\n", "models:\n" + aliases) + "policymaker_session: " + policymaker + "\n"
        self.w.push_main({"policy/params.yml": text}, "policy params")
        c.sync_main()

    def test_the_policymaker_starts_on_the_alias_of_its_session_with_any_effort_turns_and_time(self):
        self.params("{model: fable, effort: xhigh, max_turns: 120, timeout_minutes: 200}",
                    "  fable: {provider: claude, model: claude-fable-5-2}\n")
        n = self.issue("policymaker")
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["provider"], o["model"], o["effort"], o["max_turns"], o["agent_timeout"]),
                         ("claude", "claude-fable-5-2", "xhigh", "120", "200"))
        self.assertNotEqual(self.hub.report(n).get("status"), "blocked")

    def test_changing_the_alias_alone_changes_the_model_of_the_next_session(self):
        self.params("{model: top}", "  top: {provider: claude, model: claude-opus-5-5}\n")
        session_start.resolve(self.issue("policymaker"))
        self.assertEqual(self.outputs()["model"], "claude-opus-5-5")
        self.params("{model: top}", "  top: {provider: claude, model: claude-fable-5-2}\n")
        session_start.resolve(self.issue("policymaker"))
        self.assertEqual(self.outputs()["model"], "claude-fable-5-2")

    def test_an_alias_the_policy_does_not_have_blocks_the_session_with_its_name(self):
        n = self.issue(labels=["model:nowhere"])
        with self.assertRaises(SystemExit):
            session_start.resolve(n)
        self.assertEqual((self.hub.report(n)["status"], self.hub.report(n)["cause"]), ("blocked", "start:model-alias"))
        self.assertIn("nowhere", self.hub.prose(n))

    def test_a_model_the_provider_no_longer_has_ends_a_regular_role_without_a_crash_or_a_swap(self):
        self.hub.gone_models = {"claude-opus-5-5"}
        n = self.issue(labels=["model:opus"])
        with self.assertRaises(SystemExit):
            session_start.resolve(n)
        r = self.hub.report(n)
        self.assertEqual((r["status"], r["cause"]), ("blocked", "start:model-unavailable"))      # not `crashed`: no streak, no resume
        self.assertIn("`opus`", self.hub.prose(n))
        self.assertIn("claude-opus-5-5", self.hub.prose(n))

    def test_the_policymaker_starts_on_the_default_model_and_is_told_which_model_is_gone(self):
        self.params("{model: top}", "  top: {provider: claude, model: claude-opus-5-5}\n")
        self.hub.gone_models = {"claude-opus-5-5"}
        n = self.issue("policymaker")
        session_start.resolve(n)
        o = self.outputs()
        self.assertEqual((o["provider"], o["model"]), ("claude", claude_provider.DEFAULT_MODEL))
        gone = {"alias": "top", "provider": "claude", "model": "claude-opus-5-5"}
        self.assertEqual(json.loads(o["unavailable"]), gone)
        work = self.work()
        with patch.dict(os.environ, {"UNAVAILABLE": o["unavailable"]}):
            fakes.stage_session(n, work, os.path.join(self.w.tmp, "trusted-gone"))
        self.assertEqual(json.loads(read(os.path.join(work, ".session", "model-unavailable.json"))), gone)

    def test_a_working_model_leaves_no_notice(self):
        n = self.issue("policymaker")
        session_start.resolve(n)
        self.assertEqual(self.outputs()["unavailable"], "")
        work = self.work()
        fakes.stage_session(n, work, os.path.join(self.w.tmp, "trusted-ok"))
        self.assertFalse(os.path.exists(os.path.join(work, ".session", "model-unavailable.json")))

    def test_the_policy_owns_its_aliases_whole(self):
        self.w.push_main({"policy/params.yml": "shaper: orchestrator\nmodels:\n  default: {provider: claude, model: claude-haiku-5-5}\n"}, "own aliases")
        c.sync_main()
        session_start.resolve(self.issue())
        self.assertEqual(self.outputs()["model"], "claude-haiku-5-5")
        n = self.issue(labels=["model:opus"])           # the engine's own `opus` is not the loop's alias
        with self.assertRaises(SystemExit):
            session_start.resolve(n)
        self.assertEqual(self.hub.report(n)["cause"], "start:model-alias")

    def test_a_script_role_is_a_script(self):
        n = self.issue("rule")
        session_start.resolve(n)
        self.assertEqual(self.outputs()["kind"], "script")

    def test_the_start_branch_is_the_marker_or_the_existing_task_branch(self):
        n = self.issue(body="x\n<!-- start-branch: task/77 -->\n")
        self.w.branch(77, {"src/b.txt": "y"})
        session_start.resolve(n)
        self.assertEqual(self.outputs()["start"], "task/77")
        self.w.branch(n, {"src/a.txt": "x"})
        session_start.resolve(n)
        self.assertEqual(self.outputs()["start"], "task/%s" % n)

    def test_a_deleted_task_branch_starts_from_the_newest_iteration_tag(self):
        for tag in ("iter/0003/77", "iter/0005/77", "iter/0009/177"):      # the last one is task 177, not 77
            self.w.branch(77, {"src/a.txt": tag})
            fakes.sh(self.w.origin, "git", "tag", tag, "task/77")
        fakes.sh(self.w.origin, "git", "branch", "-D", "task/77")
        n = self.issue(body="x\n<!-- start-branch: task/77 -->\n")
        session_start.resolve(n)
        self.assertEqual(self.outputs()["start"], "iter/0005/77")

    def test_a_missing_start_branch_blocks_the_session_without_an_outage(self):
        n = self.issue(body="x\n<!-- start-branch: task/77 -->\n")
        with self.assertRaises(SystemExit):
            session_start.resolve(n)
        self.assertEqual(self.hub.report(n)["status"], "blocked")
        self.assertEqual(self.hub.report(n)["cause"], "start:start-branch")
        self.assertIn("task/77", self.hub.prose(n))

    def test_refusals_close_the_issue_as_blocked(self):
        for role, why in (("nobody", "no profile"), ("ghost", "no skill"), ("cmdless", "no command")):
            n = self.issue(role)
            with self.assertRaises(SystemExit):
                session_start.resolve(n)
            self.assertEqual(self.hub.report(n)["status"], "blocked", role)
            self.assertIn(why, self.hub.prose(n), role)

    def test_an_issue_outside_the_loop_is_not_touched(self):
        n = self.hub.create_issue("T", "b", labels=["role:worker"])             # no loop:iteration
        with self.assertRaises(SystemExit):
            session_start.resolve(n)
        self.assertEqual(self.hub.issues[n]["state"], "open")


class StageTest(SessionCase):
    def test_stage_writes_the_secrets_file_agent_sh_reads(self):
        n = self.issue(body="## Goal\nx\n")
        trusted = os.path.join(self.w.tmp, "trusted-secrets")
        with patch.object(requests, "consent_status", return_value=(True, None)), \
                patch.object(requests, "secrets_of_consent", return_value=["A", "B"]):
            fakes.stage_session(n, self.work(), trusted)
        self.assertEqual(read(os.path.join(trusted, "secrets")), "A\nB\n")
        self.assertFalse(os.path.exists(os.path.join(trusted, "unapproved")))

    def test_everything_the_agent_needs_is_put_in_place(self):
        n = self.issue(body="## Goal\nstage me\n")
        self.hub.post_comment(n, "trusted words")
        self.hub.cmts[n].append({"id": 9, "body": "stranger words", "author_association": "NONE", "user": {"login": "stranger"}})
        work, trusted = self.work(), os.path.join(self.w.tmp, "trusted")
        fakes.stage_session(n, work, trusted)
        issue_md = read(os.path.join(work, ".session", "issue.md"))
        self.assertIn("stage me", issue_md)
        self.assertIn("trusted words", issue_md)
        self.assertNotIn("stranger words", issue_md)
        self.assertFalse(os.path.exists(os.path.join(work, ".session", "protocol.md")))
        self.assertIn("Session protocol", read(os.path.join(trusted, "contract.md")))
        for f in ("agent.sh", "stream_filter.py", "remaining.py", "settings.json"):
            self.assertTrue(os.path.exists(os.path.join(trusted, f)), f)
        self.assertTrue(os.path.exists(os.path.join(work, ".session", "role", "SKILL.md")))
        self.assertIn(".session/", read(os.path.join(work, ".git", "info", "exclude")))
        hook = json.loads(read(os.path.join(trusted, "settings.json")))
        self.assertIn("remaining.py", hook["hooks"]["PostToolUse"][0]["hooks"][0]["command"])

    def test_machine_preparation_is_the_script_of_policy(self):
        n = self.issue()
        trusted = os.path.join(self.w.tmp, "trusted-none")
        fakes.stage_session(n, self.work(), trusted)
        self.assertNotIn("apt-get", read(os.path.join(trusted, "prepare.sh")))
        self.w.push_main({"policy/prepare.sh": "#!/usr/bin/env bash\napt-get install -y jq\n"}, "policy installs jq")
        c.sync_main()
        trusted = os.path.join(self.w.tmp, "trusted-policy")
        fakes.stage_session(n, self.work(), trusted)
        self.assertIn("apt-get install -y jq", read(os.path.join(trusted, "prepare.sh")))

    def test_the_audit_gets_the_streams_of_the_last_iterations(self):
        self.hub.artifacts = [{"id": 1, "name": "stream-0001-3", "workflow_run": {"id": 101}},
                              {"id": 2, "name": "stream-0004-9", "workflow_run": {"id": 104}},
                              {"id": 3, "name": "stream-0005-11", "workflow_run": {"id": 105}},
                              {"id": 4, "name": "stream-0005-12", "workflow_run": {"id": 106}, "expired": True}]
        n = self.hub.create_issue("A", "## Goal\nmeasure\n", labels=["role:audit", "loop:iteration 5"])
        work = self.work()
        fakes.stage_session(n, work, os.path.join(self.w.tmp, "t"))
        got = [a for a in self.hub.gh_calls if a[:2] == ("run", "download")]
        self.assertEqual([(a[2], a[4]) for a in got], [("104", "stream-0004-9"), ("105", "stream-0005-11")])
        self.assertTrue(all(a[6].startswith(os.path.join(work, ".session", "streams")) for a in got))

    def test_a_script_role_gets_its_command_and_no_skill(self):
        n = self.issue("rule")
        trusted = os.path.join(self.w.tmp, "trusted")
        fakes.stage_session(n, self.work(), trusted)
        self.assertEqual(read(os.path.join(trusted, "command.sh")), "echo shaping\n")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "skills", "rule")))

    def test_the_policymaker_gets_its_prompt_and_its_own_state_and_the_shaper_the_iterations(self):
        start.start_iteration()
        shaper = self.hub.role_issues("orchestrator")[0]["number"]
        work = self.work()
        fakes.stage_session(shaper, work, os.path.join(self.w.tmp, "t1"))
        state = json.loads(read(os.path.join(work, ".session", "loop-state.json")))
        self.assertEqual((state["iteration"], state["engine_version"]), (0, c.engine_version()))
        self.assertFalse(os.path.exists(os.path.join(work, ".session", "macro-plan.md")))
        pol = start.start_policymaker(0, "a test")
        work2 = self.work()
        fakes.stage_session(pol, work2, os.path.join(self.w.tmp, "t3"))
        self.assertIn("You are the Policymaker", read(os.path.join(work2, ".session", "policymaker.md")))
        state = json.loads(read(os.path.join(work2, ".session", "loop-state.json")))
        self.assertEqual(state["trigger"], "a test")

if __name__ == "__main__":
    unittest.main()

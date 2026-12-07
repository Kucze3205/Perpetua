"""A session provider the owner adds (#460): a session whose model alias names it runs from its start to its end on that
provider's CLI and looks, to the owner and the Policymaker, like a Claude session. The provider is the scripted test CLI
of `example_provider`, added the way the owner adds one: its two halves beside the engine's code, an alias in the policy.
"""
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import yaml

import fakes
from fakes import HERE, common as c
import example_provider
import iteration_start as start
import session_fixtures as sessions
import session_provider
import session_record
import session_start

PARAMS = fakes.POLICY_PARAMS.replace("models:\n", "models:\n  example: {provider: example, model: example-model-1}\n  gone: {provider: example, model: example-gone}\n"
                                    "  retired: {provider: example, model: example-retired}\n")
NEVER = '#!/bin/sh\ntouch "$RUNNER_TEMP/claude-called"\nexit 1\n'          # Claude Code must not be called


class OwnerProviderCase(sessions.SessionCase):
    def setUp(self):
        super().setUp()
        added = {".github/loop/" + f: Path(HERE, f).read_text() for f in ("example_provider.py", "example_provider.sh")}
        self.w.push_main(dict(added, **{"policy/params.yml": PARAMS}), "the owner adds the Example provider")
        c.sync_main()
        registered = mock.patch.dict(session_provider.PROVIDERS, {example_provider.NAME: example_provider})
        registered.start()
        self.addCleanup(registered.stop)
        self.bin = os.path.join(self.w.tmp, "bin")
        os.makedirs(self.bin)
        Path(self.bin, "claude").write_text(NEVER, newline="\n")
        os.chmod(os.path.join(self.bin, "claude"), 0o755)
        self.summary = os.path.join(self.w.tmp, "step-summary.md")
        os.environ["GITHUB_STEP_SUMMARY"] = self.summary

    def settings(self, n):
        """What "Prepare the session" outputs for session n (`session-settings`)."""
        open(self.out, "w").close()
        session_start.resolve(n)
        return self.outputs()

    def play(self, n, token="alive"):
        """The jobs of session.yml for agent session n on the Example provider: "Prepare the session", "Run the session" (the
        credential check, then, unless it is dead, the agent on the provider's CLI), "Check the usage limit" when the agent
        ended with an error, and "Take in results". Returns (the settings, the session's RUNNER_TEMP, the agent step's log)."""
        s = self.settings(n)
        work, rt = self.work(), os.path.join(self.w.tmp, "rt-%s" % n)
        trusted = os.path.join(rt, "trusted")
        os.environ["RUNNER_TEMP"] = rt
        staged = fakes.stage_session(n, work, trusted, through_epilogue=True)
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], EXAMPLE_TOKEN=token)
        provider = os.path.join(trusted, "provider.sh")
        step = self.credential_step(provider, env, rt)
        code = step["code"]
        log = ""
        if code not in ("401", "403"):
            env.update(WORK=work, KIND=s["kind"], ISSUE=str(n), AGENT_TIMEOUT="1", MODEL=s["model"], EFFORT=s["effort"],
                       MAX_TURNS=s["max_turns"], TOOLS=s["tools"], ROLE=s["role"], PROVIDER=s["provider"], ALIAS=s["alias"],
                       FALLBACK_MODEL=s["fallback"])
            r = subprocess.run(["bash", os.path.join(trusted, "agent.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            log = r.stdout

        def limit_job(_):
            got = subprocess.run(["bash", provider, "limit"], env=env, capture_output=True, text=True).stdout.split()
            return got[0], got[1] if len(got) > 1 else ""
        self.w.limit_job = limit_job
        os.environ.update(PROVIDER=s["provider"], MODEL=s["model"], ALIAS=s["alias"], EFFORT=s["effort"], CREDENTIAL=code,
                          MODELS=step.get("models", ""), MODELS_AT=step.get("models_at", ""),
                          MODEL_UNAVAILABLE="true" if os.path.exists(os.path.join(rt, "model-unavailable")) else "")      # "Note how the agent ended"
        self.w.epilogue(n, work, rt, staged)
        return s, rt, log

    def credential_step(self, provider, env, rt):
        """The step "Check the credential" of session.yml, run as it is written there: its outputs."""
        with open(os.path.join(fakes.ENGINE, ".github", "workflows", "session.yml"), encoding="utf-8") as fh:
            step = next(x for x in yaml.safe_load(fh)["jobs"]["session"]["steps"] if x.get("id") == "credential")
        out = os.path.join(rt, "github-output")
        os.makedirs(rt, exist_ok=True)
        open(out, "w", encoding="utf-8").close()
        subprocess.run(["bash", "-c", step["run"].replace('"$RUNNER_TEMP/trusted/provider.sh"', '"%s"' % provider)],
                       env=dict(env, RUNNER_TEMP=rt, GITHUB_OUTPUT=out), check=True, capture_output=True)
        return dict(line.split("=", 1) for line in Path(out).read_text().splitlines())


class OwnerProviderTest(OwnerProviderCase):
    def test_a_session_on_the_owners_provider_runs_on_its_cli_from_start_to_end(self):
        n = self.issue(labels=["model:example"])
        s, rt, log = self.play(n)
        # the session starts on the pair its alias names; the step that installs the CLI is named from the provider
        self.assertEqual((s["provider"], s["model"], s["tool"], s["tool_version"]), ("example", "example-model-1", "Example CLI", "1.0.0"))
        self.assertFalse(os.path.exists(os.path.join(rt, "claude-called")))
        # its report reads like a Claude session's, and its work went through the checks into main
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["provider"], f["model"], f["turns"], f["tokens_in"], f["tokens_out"]),
                         ("done", "example", "example-model-1", "2", "100", "20"))
        self.assertEqual(self.w.origin_file("src/example.txt"), "written by the Example CLI on example-model-1\n")
        self.assertEqual(self.hub.issues[n]["state"], "closed")
        # the timeline: live in the job log, kept for the `stream` artifact, and in the Session summary
        self.assertIn("::group::✏️ Write src/example.txt", log)
        self.assertTrue(os.path.getsize(os.path.join(rt, "stream.ndjson")))
        self.assertRegex(Path(self.summary).read_text(encoding="utf-8"), r"\| 1 \| .*Write.*src/example\.txt")
        self.assertEqual(session_record.session_summary(self.hub.issue(n), {"stream-0001-%s" % n})["stream"], "stream-0001-%s" % n)
        # the provider's credential reached its CLI; the GitHub token did not
        seen = Path(rt, "example-env").read_text().split()
        self.assertIn("EXAMPLE_TOKEN", seen)
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN"} & set(seen))

    def test_two_sessions_of_one_iteration_run_on_different_providers(self):
        on_example, on_claude = self.issue(labels=["model:example"]), self.issue()
        self.assertEqual((self.settings(on_example)["provider"], self.settings(on_claude)["provider"]), ("example", "claude"))
        self.play(on_example)
        self.w.session(on_claude, files={"src/b.txt": "B"})
        self.assertEqual((self.hub.report(on_example)["provider"], self.hub.report(on_claude)["provider"]), ("example", "claude"))
        self.assertEqual((self.hub.report(on_example)["status"], self.hub.report(on_claude)["status"]), ("done", "done"))

    def test_a_dead_credential_stops_the_start_and_the_outage_names_the_provider(self):
        n = self.issue(labels=["model:example"])
        with self.assertRaises(SystemExit):              # a red run: the owner gets the e-mail
            self.play(n, token="dead")
        rt = os.path.join(self.w.tmp, "rt-%s" % n)
        self.assertFalse(os.path.exists(os.path.join(rt, "example-prompt")))       # the agent never started
        outage = self.hub.by_label("outage")
        self.assertEqual([x["title"] for x in outage], ["OUTAGE: dead Example credential (HTTP 401)"])
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["cause"]), ("paused", "credential:401"))
        self.assertIn("blocked:rate-limit", self.hub.issues[n]["_labels"])          # it starts again once the owner closes the outage
        self.assertEqual(self.hub.issues[n]["state"], "open")

    def test_a_limit_the_provider_confirms_parks_the_session_until_the_providers_reset(self):
        n = self.issue(labels=["model:example"])
        self.play(n, token="limited")
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["provider"], f["resume_after"]), ("paused", "example", "2030-01-02T03:04:05Z"))
        self.assertIn("blocked:rate-limit", self.hub.issues[n]["_labels"])

    def test_a_model_the_provider_no_longer_has_ends_a_regular_role_without_a_crash_or_a_swap(self):
        n = self.issue(labels=["model:gone"])
        self.play(n)
        rt = os.path.join(self.w.tmp, "rt-%s" % n)
        self.assertFalse(os.path.exists(os.path.join(rt, "example-prompt")))       # the CLI never ran, on any model
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["cause"]), ("blocked", "start:model-unavailable"))      # not `crashed`: no streak, no resume
        for named in ("`gone`", "`example`", "`example-gone`"):
            self.assertIn(named, self.hub.prose(n))
        self.assertEqual(self.hub.issues[n]["state"], "closed")

    def test_the_policymaker_starts_on_the_default_model_and_is_told_which_model_is_gone(self):
        self.w.push_main({"policy/params.yml": PARAMS + "policymaker_session: {model: gone}\n"}, "the Policymaker's alias is gone")
        c.sync_main()
        n = self.hub.create_issue("P", "b", labels=["role:policymaker", "loop:iteration 1"])
        s = self.settings(n)
        self.assertEqual((s["provider"], s["model"], s["alias"], s["fallback"]), ("example", "example-gone", "gone", "example-model-2"))
        s, rt, _ = self.play(n)
        self.assertTrue(Path(rt, "example-prompt").exists())
        work = sorted(Path(self.w.tmp).glob("stagework*"))[-1]
        self.assertEqual(json.loads(Path(work, ".session", "model-unavailable.json").read_text()),
                         {"alias": "gone", "provider": "example", "model": "example-gone"})
        self.assertEqual(Path(work, "src", "example.txt").read_text(), "written by the Example CLI on example-model-2\n")

    def test_a_working_model_leaves_no_notice(self):
        n = self.issue(labels=["model:example"])
        self.play(n)
        self.assertFalse(os.path.exists(os.path.join(self.w.tmp, "rt-%s" % n, "model-unavailable")))


class ModelListTest(OwnerProviderCase):
    """The Example provider lists the models it has now (`provider.sh models`); its token `nolist` makes the listing fail."""

    def test_a_model_outside_the_list_ends_a_regular_role_before_the_cli_runs(self):
        n = self.issue(labels=["model:retired"])          # the provider's own `model` check would let it start
        self.play(n)
        self.assertFalse(Path(self.w.tmp, "rt-%s" % n, "example-prompt").exists())
        f = self.hub.report(n)
        self.assertEqual((f["status"], f["cause"]), ("blocked", "start:model-unavailable"))
        self.assertIn("`example-retired`", self.hub.prose(n))

    def test_without_a_list_the_start_is_the_providers_own_check(self):
        n = self.issue(labels=["model:retired"])
        self.play(n, token="nolist")
        self.assertTrue(Path(self.w.tmp, "rt-%s" % n, "example-prompt").exists())
        self.assertEqual(self.hub.report(n)["status"], "done")

    def test_the_list_a_session_got_is_kept_with_the_check_that_saw_it(self):
        n = self.issue(labels=["model:example"])
        self.play(n)
        kept = json.loads(self.w.origin_file(".github/loop/data/provider-models.json"))
        self.assertEqual(kept["example"]["models"], ["example-model-1", "example-model-2", "example-gone"])
        self.assertRegex(kept["example"]["changed_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertNotIn("claude", kept)                  # no Claude session ran: nothing was checked

    def test_the_same_list_again_changes_nothing_on_main(self):
        self.play(self.issue(labels=["model:example"]))
        self.play(self.issue(labels=["model:example"]))
        self.play(self.issue(labels=["model:example"]), token="nolist")      # the list goes
        self.play(self.issue(labels=["model:example"]), token="nolist")      # still none
        log = subprocess.run(["git", "log", "--format=%s", "main", "--", ".github/loop/data/provider-models.json"],
                             cwd=self.w.origin, capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(len(log), 2, log)                # it appeared, then it went: one commit each

    def test_a_listing_that_failed_drops_the_list_it_had(self):
        self.play(self.issue(labels=["model:example"]))
        self.play(self.issue(labels=["model:example"]), token="nolist")
        kept = json.loads(self.w.origin_file(".github/loop/data/provider-models.json"))
        self.assertIsNone(kept["example"]["models"])
        self.assertTrue(kept["example"]["changed_at"])

    def test_a_policymaker_on_a_model_outside_the_list_starts_on_the_default_model(self):
        self.w.push_main({"policy/params.yml": PARAMS + "policymaker_session: {model: retired}\n"},"the Policymaker's model is retired")
        c.sync_main()
        n = self.hub.create_issue("P", "b", labels=["role:policymaker", "loop:iteration 1"])
        self.play(n)
        work = sorted(Path(self.w.tmp).glob("stagework*"))[-1]
        self.assertEqual(json.loads(Path(work, ".session", "model-unavailable.json").read_text()),
                         {"alias": "retired", "provider": "example", "model": "example-retired"})
        self.assertEqual(Path(work, "src", "example.txt").read_text(), "written by the Example CLI on example-model-2\n")

    def test_a_dead_credential_keeps_the_list_it_had(self):
        self.play(self.issue(labels=["model:example"]))
        with self.assertRaises(SystemExit):
            self.play(self.issue(labels=["model:example"]), token="dead")
        kept = json.loads(self.w.origin_file(".github/loop/data/provider-models.json"))
        self.assertEqual(kept["example"]["models"], ["example-model-1", "example-model-2", "example-gone"])

    def test_the_policymaker_sees_every_providers_list_and_when_it_changed(self):
        self.play(self.issue(labels=["model:example"]))
        pol = start.start_policymaker(1, "the owner asked")
        work = self.work()
        fakes.stage_session(pol, work, os.path.join(self.w.tmp, "pol-trusted"))
        seen = json.loads(Path(work, ".session", "loop-state.json").read_text(encoding="utf-8"))["provider_models"]
        self.assertEqual(seen["example"]["models"], ["example-model-1", "example-model-2", "example-gone"])
        self.assertTrue(seen["example"]["changed_at"])
        self.assertEqual(seen["claude"], {"models": None, "changed_at": None})      # no Claude session has asked yet


if __name__ == "__main__":
    unittest.main()

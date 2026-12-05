"""Pure logic: reports, globs, causes of failure, and verdicts. No network, no git."""
import json
import os
import tempfile
import unittest

import fakes
from fakes import common as c, iteration as it
import claude_provider
import merge

REPORT = c.MARK + "\n```yaml\nstatus: done\ncommit: 9f3c1ab\n```\nProse.\n\n## What next\n- nothing\n"


class CacheReadShareTest(unittest.TestCase):
    def test_the_share_counts_all_context_tokens_and_not_the_output(self):
        self.assertEqual(it.cache_read_share({"in": 10, "out": 999, "cache_read": 60, "cache_write": 30}), 0.6)

    def test_no_context_tokens_is_no_share(self):
        self.assertIsNone(it.cache_read_share({"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}))


class ReportTest(unittest.TestCase):
    def test_fields_reads_scalars(self):
        self.assertEqual(c.fields(REPORT), {"status": "done", "commit": "9f3c1ab"})

    def test_fields_cuts_an_inline_comment(self):
        self.assertEqual(c.fields("```yaml\nresult: pass   # or fail\n```")["result"], "pass")

    def test_set_fields_overwrites_adds_and_deletes(self):
        b = c.set_fields(REPORT, {"status": "partial", "attempts": 2, "commit": None})
        self.assertEqual(c.fields(b), {"status": "partial", "attempts": "2"})
        self.assertIn("## What next", b)
        self.assertTrue(b.startswith(c.MARK))

    def test_set_fields_makes_the_block_when_missing(self):
        b = c.set_fields("Prose only.\n", {"status": "crashed"})
        self.assertEqual(c.fields(b), {"status": "crashed"})
        self.assertIn("Prose only.", b)

    def test_section_cuts_to_the_next_one(self):
        body = "## Goal\nx\n\n## Verification\n`make test`\n\n## Context\ny\n"
        self.assertEqual(c.section(body, "Verification"), "`make test`")
        self.assertEqual(c.section(body, "Budget"), "")

    def test_marker(self):
        self.assertEqual(c.marker("x\n<!-- limits: {\"a\": 1} -->\n", "limits"), '{"a": 1}')
        self.assertIsNone(c.marker("x", "limits"))

    def test_trust_in_the_author(self):
        self.assertTrue(c.trusted({"author_association": "OWNER", "user": {"login": "x"}}))
        self.assertTrue(c.trusted({"author_association": "NONE", "user": {"login": "github-actions[bot]"}}))
        self.assertFalse(c.trusted({"author_association": "CONTRIBUTOR", "user": {"login": "stranger"}}))

    def test_set_output_keeps_a_value_on_one_line(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            path = fh.name
        os.environ["GITHUB_OUTPUT"] = path
        try:
            c.set_output(tools="a,b\nevil=1")
            with open(path) as fh:
                self.assertEqual(fh.read(), "tools=a,b evil=1\n")
        finally:
            os.environ.pop("GITHUB_OUTPUT")
            os.unlink(path)


class ListIssuesTest(unittest.TestCase):
    def test_a_limit_is_one_call_for_the_newest_issues_without_pull_requests(self):
        asked = []
        page = [{"number": 9}, {"number": 8, "pull_request": {}}, {"number": 7}]
        c_api, c_list = c.api, c.api_list
        c.api = lambda path, *a, **k: asked.append(path) or page
        c.api_list = lambda path: self.fail("the limit reads no further pages")
        try:
            self.assertEqual([x["number"] for x in c.list_issues(state="all", labels=("loop:map",), limit=2)], [9, 7])
        finally:
            c.api, c.api_list = c_api, c_list
        self.assertEqual(len(asked), 1)
        self.assertIn("per_page=2", asked[0])


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.w = fakes.World()
        self.n = self.w.hub.create_issue("t", "b", labels=["role:worker"])

    def tearDown(self):
        self.w.close()

    def test_engine_fields_survive_and_cannot_be_forged(self):
        c.update_report(self.n, {"verdict": "accepted", "attempts": 2})
        c.publish(self.n, c.MARK + "\n```yaml\nstatus: done\nverdict: forged\nmerged: true\n```\nx\n")
        f = self.w.hub.report(self.n)
        self.assertEqual(f["verdict"], "accepted")
        self.assertEqual(f["attempts"], "2")
        self.assertEqual(f["status"], "done")
        self.assertNotIn("merged", f)

    def test_one_marked_comment_only(self):
        c.publish(self.n, "first")
        c.publish(self.n, "second")
        self.assertEqual(len(self.w.hub.cmts[self.n]), 1)
        self.assertIn("second", self.w.hub.cmts[self.n][0]["body"])


class SafeReadTest(unittest.TestCase):
    def test_refuses_symlinks_and_escapes(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, ".session"))
        secret = os.path.join(tempfile.mkdtemp(), "secret")
        for path, text in ((secret, "token"), (os.path.join(d, ".session", "ok.md"), "fine")):
            with open(path, "w") as fh:
                fh.write(text)
        self.assertEqual(c.safe_read(d, ".session/ok.md"), "fine")
        self.assertIsNone(c.safe_read(d, ".session/missing.md"))
        try:
            os.symlink(secret, os.path.join(d, ".session", "link.md"))
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        self.assertIsNone(c.safe_read(d, ".session/link.md"))


class GlobTest(unittest.TestCase):
    def test_patterns(self):
        self.assertTrue(c.path_match("journal/0001.md", ["journal/**"]))
        self.assertTrue(c.path_match("journal/a/b.md", ["journal/"]))
        self.assertTrue(c.path_match("engine.yml", ["engine.yml"]))
        self.assertFalse(c.path_match("src/engine.yml", ["engine.yml"]))
        self.assertTrue(c.path_match("a/b/c.py", ["**/c.py"]))
        self.assertTrue(c.path_match("c.py", ["**/c.py"]))
        self.assertTrue(c.path_match("src/x.py", ["src/*.py"]))
        self.assertFalse(c.path_match("src/a/x.py", ["src/*.py"]))
        self.assertFalse(c.path_match("x", []))


class CauseTest(unittest.TestCase):
    def cause(self, payload, exit_code="0"):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            fh.write(payload if isinstance(payload, str) else json.dumps(payload))
        try:
            return claude_provider.machine_cause(fh.name, exit_code)
        finally:
            os.unlink(fh.name)

    def test_auth_401_despite_subtype_success(self):
        cause, limited, _ = self.cause({"subtype": "success", "is_error": True, "api_error_status": 401, "terminal_reason": "api_error"})
        self.assertEqual(cause, "api_error_status=401 terminal_reason=api_error")
        self.assertFalse(limited)

    def test_subscription_limit(self):
        self.assertTrue(self.cause({"is_error": True, "result": "You've hit your session limit"})[1])

    def test_reset_in_seconds_and_in_milliseconds(self):
        self.assertEqual(self.cause('{"resetsAt": 1790000000}')[2], self.cause('{"resets_at": 1790000000000}')[2])

    def test_reset_from_the_cli_text(self):
        ref = c.parse_time("2026-09-26T06:24:22Z")
        self.assertEqual(claude_provider.text_reset("hit your session limit · resets 7:20am (UTC)", ref), c.parse_time("2026-09-26T07:20:00Z"))
        self.assertEqual(claude_provider.text_reset("resets 5am (UTC)", ref), c.parse_time("2026-09-27T05:00:00Z"))
        self.assertEqual(claude_provider.text_reset("resets 3pm (Europe/Warsaw)", ref), c.parse_time("2026-09-26T13:00:00Z"))
        self.assertEqual(claude_provider.text_reset("resets Oct 2, 5am (UTC)", ref), c.parse_time("2026-10-02T05:00:00Z"))
        self.assertIsNone(claude_provider.text_reset("no date", ref))

    def test_plain_failure(self):
        self.assertEqual(self.cause({"is_error": False, "result": "ok"}, exit_code="124"), ("exit=124", False, None))

    def test_no_file(self):
        cause, limited, _ = claude_provider.machine_cause("/no/such.json", "1")
        self.assertIn("no-execution-file", cause)
        self.assertFalse(limited)

    def test_usage_from_the_model_breakdown(self):
        got = {"num_turns": 4, "usage": {"input_tokens": 1, "output_tokens": 1},
               "modelUsage": {"a": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 3, "cacheCreationInputTokens": 2},
                              "b": {"inputTokens": 1, "outputTokens": 1}}}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(got, fh)
        try:
            u = claude_provider.usage_fields(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertEqual((u["tokens_in"], u["tokens_out"], u["cache_read"], u["cache_write"], u["turns"]), (11, 6, 3, 2, 4))
        self.assertEqual(json.loads(u["models"])["a"]["in"], 10)

    def test_usage_without_a_file(self):
        self.assertIsNone(claude_provider.usage_fields("/no/such.json")["turns"])


class RunIssueTest(unittest.TestCase):
    def test_run_issue_cuts_the_role(self):
        self.assertEqual(c.run_issue("session #12 · worker"), "session #12")
        self.assertNotEqual(c.run_issue("session #123"), "session #12")


class FrontmatterTest(unittest.TestCase):
    def test_frontmatter(self):
        fm, body = it.frontmatter("---\naim: x\nconstraints: [a]\n---\nrest\n")
        self.assertEqual((fm["aim"], fm["constraints"], body), ("x", ["a"], "rest\n"))
        self.assertEqual(it.frontmatter("no front")[0], {})


class VerdictTest(unittest.TestCase):
    def test_last_json_line_wins(self):
        self.assertEqual(it.parse_verdict('log\n{"verdict": "x"}\nmore\n{"verdict": "accepted"}\n'), {"verdict": "accepted"})
        self.assertIsNone(it.parse_verdict("no json here"))
        self.assertIsNone(it.parse_verdict("{broken"))


class VerificationRulesTest(unittest.TestCase):
    def test_the_session_may_run_its_own_one_line_verification(self):
        body = '## Verification\n`test "$(cat a.txt)" = "x (1)"`\n## Context\n'
        self.assertEqual(merge.verification_rules(body), [r'Bash(test "$\(cat a.txt\)" = "x \(1\)")'])

    def test_no_rule_without_a_verification_or_for_a_multi_line_one(self):
        self.assertEqual(merge.verification_rules("## Goal\nx"), [])
        self.assertEqual(merge.verification_rules("## Verification\n```\na\nb\n```\n"), [])


if __name__ == "__main__":
    unittest.main()


class DispatchTest(unittest.TestCase):
    def test_nothing_is_dispatched_while_autopilot_is_off(self):
        """A workflow dispatched with the switch off would start and end Skipped: an empty run in the owner's list."""
        from unittest import mock
        with mock.patch.object(c, "autopilot_on", return_value=False), mock.patch.object(c.subprocess, "run") as run:
            self.assertFalse(c.workflow_run("session.yml", issue=1))
        run.assert_not_called()

    def test_a_workflow_is_dispatched_while_autopilot_is_on(self):
        from unittest import mock
        with mock.patch.object(c, "autopilot_on", return_value=True), \
                mock.patch.object(c.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(c.workflow_run("session.yml", issue=1))
        self.assertEqual(run.call_args[0][0], ["gh", "workflow", "run", "session.yml", "-f", "issue=1"])

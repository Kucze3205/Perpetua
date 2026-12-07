"""The session provider: the one place the engine meets an agent CLI (ADR-0008). Claude is the only provider in the box;
the engine outside it starts, watches and ends a session without knowing which CLI ran it."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import io
import unittest
import urllib.error
from unittest import mock
from datetime import datetime, timezone
from unittest import mock

import yaml

import fakes
from fakes import ENGINE, LOOP_DIR
import claude_provider
import session_provider


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class ProviderTest(unittest.TestCase):
    def test_claude_is_the_only_provider_in_the_box_and_the_default(self):
        self.assertEqual(list(session_provider.PROVIDERS), ["claude"])
        self.assertIs(session_provider.get(), claude_provider)

    def test_a_session_the_limit_ended_reads_as_the_common_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "claude-execution-output.json"), "w", encoding="utf-8") as fh:
                json.dump({"type": "result", "is_error": True, "terminal_reason": "rate_limit", "result": "hit your session limit",
                           "resetsAt": 1790000000, "num_turns": 3, "usage": {"input_tokens": 5, "output_tokens": 6}}, fh)
            got = session_provider.get().result(tmp, "1")
        self.assertEqual(set(got), {"cause", "limited", "reset", "usage", "limits"})
        self.assertEqual(got["cause"], "terminal_reason=rate_limit exit=1")
        self.assertTrue(got["limited"])
        self.assertEqual(got["reset"], datetime(2026, 9, 21, 14, 13, 20, tzinfo=timezone.utc))
        self.assertEqual((got["usage"]["turns"], got["usage"]["tokens_in"], got["usage"]["tokens_out"]), (3, 5, 6))

    def test_a_session_that_left_no_result_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = session_provider.get().result(tmp, "137")
        self.assertEqual((got["cause"], got["limited"], got["reset"], got["usage"]["turns"]), ("no-execution-file exit=137", False, None, None))


    def test_the_claude_half_answers_the_session_machine_without_the_engine(self):
        """`claude_provider.sh credential | limit` run it alone on a machine of the session (no engine, standard library)."""
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(os.path.join(LOOP_DIR, "claude_provider.py"), tmp)
            r = subprocess.run([sys.executable, "-S", os.path.join(tmp, "claude_provider.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("usage", r.stderr)
        self.assertIn("claude_provider.py", claude_provider.FILES)

    def test_the_limit_check_says_whether_and_until_when(self):
        def said(answer):
            out = io.StringIO()
            with mock.patch.object(claude_provider, "probe_limit", return_value=answer), contextlib.redirect_stdout(out):
                claude_provider.main(["claude_provider.py", "limit"])
            return out.getvalue().strip()
        self.assertEqual(said((True, datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc))), "true 2030-01-02T03:04:05Z")
        self.assertEqual(said((True, None)), "true")
        self.assertEqual(said((False, None)), "false")


def windows(five, seven=None, status="allowed"):
    w = {"five_hour": {"utilization": five, "resetsAt": 1794835200}}
    if seven is not None:
        w["seven_day"] = {"utilization": seven, "resetsAt": 1794942000}
    return {"type": "rate_limit_event", "rate_limit_info": {"status": status, "unifiedWindows": w}}


class ModelUnavailableTest(unittest.TestCase):
    """#463: a model id the provider does not know (HTTP 404) is told from a usage limit (HTTP 429)."""
    def answer(self, code, token="t"):
        err = urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(b"{}")) if code else OSError("down")
        with mock.patch.dict(os.environ, {claude_provider.CREDENTIAL: token}), \
                mock.patch.object(claude_provider.urllib.request, "urlopen", side_effect=err if code != 200 else None):
            return claude_provider.model_unavailable("claude-gone-1")

    def test_an_unknown_model_is_unavailable(self):
        self.assertTrue(self.answer(404))

    def test_a_limit_a_live_model_or_a_network_failure_is_not(self):
        for code in (429, 200, 401, 500, 0):
            self.assertFalse(self.answer(code), code)

    def test_without_a_credential_nothing_is_asked(self):
        with mock.patch.dict(os.environ, {claude_provider.CREDENTIAL: ""}), \
                mock.patch.object(claude_provider.urllib.request, "urlopen", side_effect=AssertionError("no call")):
            self.assertFalse(claude_provider.model_unavailable("claude-gone-1"))



class LimitSnapshotTest(unittest.TestCase):
    """#453: how much of the 5-hour and 7-day limit the pass had used, from the last limit event of its stream."""
    def limits(self, events):
        with tempfile.TemporaryDirectory() as tmp:
            if events is not None:
                with open(os.path.join(tmp, "stream.ndjson"), "w", encoding="utf-8") as fh:
                    fh.write("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in events))
            return session_provider.get().result(tmp, "0")["limits"]

    def test_the_last_event_with_windows_gives_the_percentages_and_resets(self):
        got = self.limits([windows(0.1, 0.4), {"type": "assistant"}, windows(0.16, 0.52), {"type": "result"}])
        self.assertEqual(got, {"five_hour": {"used_pct": 16, "resets_at": "2026-11-16T13:20:00Z"},
                               "seven_day": {"used_pct": 52, "resets_at": "2026-11-17T19:00:00Z"}})

    def test_a_rejection_without_windows_keeps_the_reading_before_it(self):
        rejected = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1794835200}}
        self.assertEqual(self.limits([windows(0.99, 0.88), rejected])["five_hour"]["used_pct"], 99)

    def test_a_window_the_event_does_not_report_is_not_measured(self):
        self.assertEqual(self.limits([windows(0.2)])["seven_day"], None)

    def test_no_event_with_windows_is_no_measurement(self):
        self.assertIsNone(self.limits([{"type": "assistant"}, {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}]))
        self.assertIsNone(self.limits([]))
        self.assertIsNone(self.limits(None))                       # the session died before its stream

    def test_garbage_in_the_stream_is_no_measurement(self):
        self.assertIsNone(self.limits(["{broken", {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": "x"}}}}]))


class ModelListTest(unittest.TestCase):
    """#465: the models Claude has now are the ids `GET /v1/models` answers (#440); no list when the answer is not one complete page."""
    def asked(self, reply, token="t"):
        """What `models()` gives when the provider answers `reply` (a body, or an exception it raises)."""
        urlopen = mock.patch.object(claude_provider.urllib.request, "urlopen",
                                    **({"side_effect": reply} if isinstance(reply, Exception) else {"return_value": io.BytesIO(reply)}))
        with mock.patch.dict(os.environ, {claude_provider.CREDENTIAL: token}), urlopen as called:
            got = claude_provider.models()
        return got, called

    @staticmethod
    def page(ids=fakes.CLAUDE_MODEL_IDS, **more):
        return json.dumps(dict({"data": [{"type": "model", "id": i} for i in ids], "has_more": False}, **more)).encode()

    def test_the_ids_the_answer_lists_are_the_list_in_its_order(self):
        got, called = self.asked(self.page())
        self.assertEqual(got, list(fakes.CLAUDE_MODEL_IDS))
        self.assertIn("/v1/models", called.call_args[0][0].full_url)

    def test_without_a_credential_nothing_is_asked(self):
        got, called = self.asked(AssertionError("no call"), token="")
        self.assertIsNone(got)
        called.assert_not_called()

    def test_a_failed_or_partial_answer_is_no_list(self):
        http = lambda code: urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(b"{}"))
        for reply in (http(401), http(429), OSError("down"), b"not json", self.page(has_more=True), self.page(ids=[]),
                      json.dumps({"data": "claude-x"}).encode(), json.dumps({"models": []}).encode()):
            self.assertIsNone(self.asked(reply)[0], reply)

    def test_the_script_prints_one_id_per_line_or_nothing(self):
        def said(answer):
            out = io.StringIO()
            with mock.patch.object(claude_provider, "models", return_value=answer), contextlib.redirect_stdout(out):
                code = claude_provider.main(["claude_provider.py", "models"])
            return code, out.getvalue()
        self.assertEqual(said(["claude-a", "claude-b"]), (0, "claude-a\nclaude-b\n"))
        self.assertEqual(said(None), (1, ""))

    @unittest.skipUnless(shutil.which("bash") and shutil.which("python3"), "needs bash and python3 (the session machines)")
    def test_the_shell_half_answers_models_and_a_missing_credential_gives_no_list(self):
        env = {k: v for k, v in os.environ.items() if k != claude_provider.CREDENTIAL}
        r = subprocess.run(["bash", os.path.join(LOOP_DIR, "claude_provider.sh"), "models"], env=env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)


CLAUDE = re.compile(r"claude|anthropic", re.I)


def code_of(text, comment):
    """The lines of a file that run, without its comments, the provider's credential name (GitHub hands a secret over only
    by its literal name) and the names of the files its CLI leaves (data, read by the provider)."""
    lines = [l.split(comment, 1)[0] if not l.strip().startswith(comment) else "" for l in text.splitlines()]
    return re.sub(r"CLAUDE_CODE_OAUTH_TOKEN", "", "\n".join(lines))


class SeamTest(unittest.TestCase):
    def test_the_engine_that_starts_watches_and_ends_a_session_names_no_claude(self):
        for name in ("loop.py", "session_start.py", "session_finalize.py", "watchdog.py", "common.py"):
            code = code_of(read(os.path.join(LOOP_DIR, name)), "#")
            code = re.sub(r'"claude-[a-z0-9-]+"|"provider": "claude"', "", code)      # the default model aliases (#459)
            self.assertIsNone(CLAUDE.search(code), name)

    def test_the_session_workflow_runs_the_agent_cli_only_through_the_provider(self):
        self.assertIsNone(CLAUDE.search(code_of(read(os.path.join(LOOP_DIR, "agent.sh")), "#")))
        for name in ("session.yml", "watchdog.yml"):
            doc = yaml.safe_load(read(os.path.join(ENGINE, ".github", "workflows", name)))
            runs = "\n".join(s.get("run", "") for j in doc["jobs"].values() for s in j.get("steps", []))
            self.assertIsNone(CLAUDE.search(code_of(runs, "# ")), name)

    def test_a_providers_credential_reaches_only_the_tokenless_jobs_of_its_own_sessions(self):
        """GitHub hands a secret over only by its literal name: each one is wired for its own provider's sessions alone, in the
        session job and in "Check the usage limit", never in a job that holds the GitHub token."""
        jobs = yaml.safe_load(read(os.path.join(ENGINE, ".github", "workflows", "session.yml")))["jobs"]
        for p in session_provider.PROVIDERS.values():
            wired = "${{ needs.prep.outputs.provider == '%s' && secrets.%s || '' }}" % (p.NAME, p.CREDENTIAL)
            for job_id, job in jobs.items():
                text = str(job)
                if job_id in ("session", "limit"):
                    self.assertEqual(job["permissions"], {}, job_id)
                    self.assertIn(wired, text, job_id)
                self.assertEqual(text.count("secrets." + p.CREDENTIAL), text.count(wired), job_id)
                if "secrets." + p.CREDENTIAL in text:
                    self.assertIn(job_id, ("session", "limit"))


if __name__ == "__main__":
    unittest.main()

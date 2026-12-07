"""engine_update.py against real git repositories: python3 -m unittest discover -s skills/perpetua-setup"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_update.py")


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def write(root, path, text):
    path = os.path.join(root, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as fh:
        return fh.read()


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.engine = os.path.join(self.tmp, "engine")
        self.loop = os.path.join(self.tmp, "loop")
        write(self.engine, "ENGINE_VERSION", "1.0.0\n")
        write(self.engine, ".github/loop/loop.py", "a = 1\nb = 2\nc = 3\n")
        write(self.engine, "policy/params.yml", "shaper: null\n")
        write(self.engine, ".github/loop/old.py", "gone soon\n")
        shutil.copytree(self.engine, self.loop)
        git(self.loop, "init", "-q")
        git(self.loop, "add", "-A")
        git(self.loop, "commit", "-qm", "Perpetua engine 1.0.0")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args):
        r = subprocess.run([sys.executable, SCRIPT, *args], cwd=self.loop, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def record_base(self):
        git(self.loop, "branch", "perpetua/engine", self.run_script("snapshot", self.engine))

    def release(self):
        write(self.engine, "ENGINE_VERSION", "1.1.0\n")
        write(self.engine, ".github/loop/loop.py", "a = 1\nb = 2\nc = 30\n")
        write(self.engine, ".github/loop/new.py", "new\n")
        os.remove(os.path.join(self.engine, ".github/loop/old.py"))

    def test_the_snapshot_equals_the_setup_copy(self):
        snapshot = self.run_script("snapshot", self.engine)
        self.assertEqual(git(self.loop, "rev-parse", snapshot + "^{tree}"), git(self.loop, "rev-parse", "HEAD^{tree}"))

    def test_local_changes_survive_and_upstream_changes_arrive(self):
        self.record_base()
        write(self.loop, ".github/loop/loop.py", "a = 10\nb = 2\nc = 3\n")
        write(self.loop, "policy/params.yml", "shaper: orchestrator\n")
        git(self.loop, "commit", "-qam", "local")
        self.release()
        report = json.loads(self.run_script("merge", self.engine))
        self.assertEqual((report["status"], report["from"], report["to"]), ("merged", "1.0.0", "1.1.0"))
        self.assertEqual(read(self.loop, ".github/loop/loop.py"), "a = 10\nb = 2\nc = 30\n")
        self.assertEqual(read(self.loop, "policy/params.yml"), "shaper: orchestrator\n")
        self.assertTrue(os.path.exists(os.path.join(self.loop, ".github/loop/new.py")))
        self.assertFalse(os.path.exists(os.path.join(self.loop, ".github/loop/old.py")))
        self.assertEqual(report["definitions"], [])

    def test_a_collision_is_reported_with_markers(self):
        self.record_base()
        write(self.loop, ".github/loop/loop.py", "a = 1\nb = 2\nc = 99\n")
        git(self.loop, "commit", "-qam", "local")
        self.release()
        report = json.loads(self.run_script("merge", self.engine))
        self.assertEqual(report["status"], "conflicts")
        self.assertEqual(report["conflicts"], [".github/loop/loop.py"])
        self.assertIn("<<<<<<<", read(self.loop, ".github/loop/loop.py"))

    def test_nothing_new_is_up_to_date(self):
        self.record_base()
        write(self.loop, "policy/params.yml", "shaper: orchestrator\n")
        git(self.loop, "commit", "-qam", "local")
        self.assertEqual(json.loads(self.run_script("merge", self.engine))["status"], "up-to-date")

    def test_the_published_update_leaves_the_mark_the_engine_reads_as_its_rollback_boundary(self):
        self.record_base()
        self.release()
        self.run_script("merge", self.engine)
        git(self.loop, "commit", "-qm", "Perpetua engine update 1.0.0 -> 1.1.0")
        self.assertEqual(self.run_script("mark"), git(self.loop, "rev-parse", "HEAD"))
        with open(os.path.join(REAL_ENGINE, ".github", "loop", "policy_rollback.py"), encoding="utf-8") as fh:
            name = re.search(r'^MARK = "([^"]+)"', fh.read(), re.M).group(1)
        self.assertEqual(git(self.loop, "rev-list", "-n", "1", name), git(self.loop, "rev-parse", "HEAD"))
        write(self.loop, "policy/params.yml", "shaper: orchestrator\n")
        git(self.loop, "commit", "-qam", "the next update")
        self.run_script("mark")
        self.assertEqual(git(self.loop, "rev-list", "-n", "1", name), git(self.loop, "rev-parse", "HEAD"))     # it moves

    def test_a_loop_without_the_branch_is_refused(self):
        r = subprocess.run([sys.executable, SCRIPT, "merge", self.engine], cwd=self.loop, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("perpetua/engine", r.stderr)


REAL_ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "engine")


class CheckTest(unittest.TestCase):
    """`check` after a merge, in a loop holding the real engine: it repairs what the engine's rules can and refuses the rest."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.loop = os.path.join(self.tmp, "loop")
        shutil.copytree(REAL_ENGINE, self.loop, ignore=shutil.ignore_patterns("__pycache__"))
        write(self.loop, "execution/profiles.yml", "orch:\n  agent: false\n  command: echo\n")
        self.params("shaper: orch")
        git(self.loop, "init", "-q")
        git(self.loop, "add", "-A")
        git(self.loop, "commit", "-qm", "loop")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def params(self, shaper_line):
        text = read(self.loop, "policy/params.yml") if os.path.exists(os.path.join(self.loop, "policy/params.yml")) else ""
        text = re.sub(r"(?m)^shaper:.*$", shaper_line, text, count=1)
        write(self.loop, "policy/params.yml", text)

    def run_check(self):
        r = subprocess.run([sys.executable, SCRIPT, "check"], cwd=self.loop, capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout), r.stderr

    def test_a_field_the_engine_no_longer_reads_is_removed_and_the_report_says_so(self):
        text = read(self.loop, "policy/params.yml")
        write(self.loop, "policy/params.yml", text.replace("  fix_rounds: 2 ", "  merge_conflict_retries: 3\n  fix_rounds: 2 "))
        code, report, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "passes")
        self.assertEqual([(f["field"], f["value"]) for f in report["fixes"]], [("limits.merge_conflict_retries", 3)])
        self.assertEqual(report["definitions"], ["policy/params.yml"])
        self.assertEqual(read(self.loop, "policy/params.yml"), text)
        self.assertEqual(self.run_check()[1]["fixes"], [])

    def test_a_loop_on_the_old_model_shape_keeps_every_model_and_starts_again(self):
        text = read(self.loop, "policy/params.yml")
        old = (text.replace("  model: opus ", "  model: claude-opus-5-5 ")
               .replace("default: {provider: claude, model: claude-sonnet-5-5}", "default: claude-sonnet-5-5")
               .replace("opus: {provider: claude, model: claude-opus-5-5}", "opus: claude-opus-5-5   # strong")
               .replace("  fix_rounds: 2 ", "  backoff_hours: [1, 5, 24]\n  fix_rounds: 2 "))
        self.assertNotEqual(old, text)
        write(self.loop, "policy/params.yml", old)
        engine_yml = read(self.loop, "engine.yml")
        write(self.loop, "engine.yml", engine_yml.replace("policymaker:\n", "policymaker:\n  model: claude-opus-5-5\n")
              + "policymaker_session_ceilings:\n  models: [claude-opus-5-5, claude-sonnet-5-5]\n  max_turns: 150\n")
        code, report, _ = self.run_check()
        self.assertEqual((code, report["status"], report["reasons"]), (0, "passes", []))
        self.assertEqual(sorted((f["file"], f["field"]) for f in report["fixes"]),
                         [("engine.yml", "policymaker.model"), ("engine.yml", "policymaker_session_ceilings"),
                          ("policy/params.yml", "limits.backoff_hours"), ("policy/params.yml", "models.default"),
                          ("policy/params.yml", "models.opus"), ("policy/params.yml", "policymaker_session.model")])
        self.assertEqual(report["definitions"], ["engine.yml", "policy/params.yml"])
        self.assertEqual(read(self.loop, "engine.yml"), engine_yml)
        self.assertEqual(read(self.loop, "policy/params.yml"), text.replace(
            "opus: {provider: claude, model: claude-opus-5-5}", "opus: {provider: claude, model: claude-opus-5-5}   # strong"))
        self.assertEqual(self.run_check()[1]["fixes"], [])

    def test_a_clean_policy_passes_with_nothing_to_report(self):
        code, report, _ = self.run_check()
        self.assertEqual((code, report["status"], report["fixes"], report["definitions"]), (0, "passes", [], []))

    def test_a_refusal_no_rule_can_repair_fails_the_update_and_is_left_alone(self):
        self.params("shaper: ghost")
        before = read(self.loop, "policy/params.yml")
        code, report, _ = self.run_check()
        self.assertEqual((code, report["status"], report["fixes"]), (1, "refused", []))
        self.assertIn("shaper `ghost`", report["reasons"][0])
        self.assertEqual(read(self.loop, "policy/params.yml"), before)


if __name__ == "__main__":
    unittest.main()

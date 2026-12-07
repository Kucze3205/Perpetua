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

    def test_the_routed_fork_leaves_with_the_update_and_what_still_runs_it_is_reported(self):
        self.record_base()
        for path in (".github/loop/role_runtime.py", ".github/loop/tool_broker.py", ".github/loop/cloud-providers.json",
                     ".github/workflows/routed-proof.yml"):
            write(self.loop, path, "routed\n")
        write(self.loop, ".github/loop/tests/test_role_runtime.py", "import role_runtime\n")
        write(self.loop, ".github/loop/tests/test_routed_session.py", "PATH = '.github/loop/runtime_entry.py'\n")
        write(self.loop, ".github/loop/tests/test_labview.py", "import labview\n")
        write(self.loop, ".github/loop/labview.py", "x = 1\n")
        write(self.loop, ".github/workflows/session.yml", "run: python3 .github/loop/runtime_entry.py\n")
        write(self.loop, ".github/workflows/evaluator-readiness.yml", "env: {LOOP_BROKER_INTEGRATION: '1'}\n")
        git(self.loop, "add", "-A")
        git(self.loop, "commit", "-qm", "the routed fork")
        self.release()
        report = json.loads(self.run_script("merge", self.engine))
        self.assertEqual(report["routed"], {
            "removed": [".github/loop/cloud-providers.json", ".github/loop/role_runtime.py",
                        ".github/loop/tests/test_role_runtime.py", ".github/loop/tests/test_routed_session.py",
                        ".github/loop/tool_broker.py", ".github/workflows/routed-proof.yml"],
            "references": [".github/workflows/evaluator-readiness.yml", ".github/workflows/session.yml"]})
        for path in report["routed"]["removed"]:
            self.assertFalse(os.path.exists(os.path.join(self.loop, path)), path)
        self.assertEqual(git(self.loop, "status", "--porcelain", "--", ".github/loop/role_runtime.py"), "D  .github/loop/role_runtime.py")
        for path in (".github/loop/labview.py", ".github/loop/tests/test_labview.py", ".github/workflows/session.yml"):
            self.assertTrue(os.path.exists(os.path.join(self.loop, path)), path)

    def test_a_loop_not_on_the_routed_fork_keeps_its_own_files_of_the_same_names(self):
        self.record_base()
        write(self.loop, ".github/loop/credential_store.py", "mine\n")
        git(self.loop, "add", "-A")
        git(self.loop, "commit", "-qm", "local")
        self.release()
        report = json.loads(self.run_script("merge", self.engine))
        self.assertEqual(report["routed"], {"removed": [], "references": []})
        self.assertEqual(read(self.loop, ".github/loop/credential_store.py"), "mine\n")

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


def yaml_of(root, path):
    import yaml
    return yaml.safe_load(read(root, path)) or {}


# The definitions of ConnectWithLabview on engine 0.8.0 with the routed fork (decision #406), trimmed: what the routed
# mode added to `policy/params.yml` and `engine.yml`, and its roles.
ROUTED_PARAMS = """\
shaper: orchestrator             # the role that decides what an iteration does and writes its task graph (execution layer)
criterion: "best quality of accepted results per unit of subscription quota consumed"
# Explicit ordered candidates by task class. role name selects a matching class;
# route:<class> selects another declared class. New roles use the declared default.
routing:
  tasks:
    default: &implementation
      - {provider: claude, model: claude-sonnet-5-5}
      - {provider: codex, model: gpt-6.1-sol}
      - {provider: copilot, model: gpt-5.6-luna}
    implementation: *implementation
    orchestrator:
      - {provider: claude, model: claude-opus-5-5}
      - {provider: codex, model: gpt-6.1-sol}
    researcher: &planning
      - {provider: codex, model: gpt-6.1-sol}
      - {provider: claude, model: claude-sonnet-5-5}
    benchmark: *implementation
    policymaker:
      - {provider: claude, model: claude-opus-5-5}
      - {provider: codex, model: gpt-6.1-sol}
    evaluator:
      - {provider: claude, model: claude-opus-5-5}
      - {provider: codex, model: gpt-6.1-sol}
    audit:
      - {provider: codex, model: gpt-6.1-sol}
      - {provider: claude, model: claude-sonnet-5-5}
    evaluator-verifier: &review
      - {provider: codex, model: gpt-6.1-sol}
      - {provider: claude, model: claude-sonnet-5-5}
      - {provider: copilot, model: gpt-5.6-luna}
    review: *review
    reviewer: *review
policymaker_session:                 # model id (not an alias); bounded by engine.yml policymaker_session_ceilings
  model: claude-opus-5-5
  effort: high
  max_turns: 60
  timeout_minutes: 90
models:                          # label `model:<alias>` on a task -> model id; `default` when there is no label
  default: claude-sonnet-5-5
  opus: claude-opus-5-5
efforts: [low, medium, high]
ceilings:
  job_minutes: 240
  iteration_minutes: null
  max_turns: 150
policymaker_triggers:
  every_iterations: 3
  no_progress: 3
context:                         # what each model request carries of the session history; bounded by engine.yml context_ceilings
  history_bytes: 40000
  recent_turns: 5
limits:
  fix_rounds: 2
  successor_generations: 3
  merge_conflict_retries: 3
  backoff_hours: [1, 5, 24]
policymaker_only_roles: [evaluator, audit]
audit_exports_window: 3
stream_retention_iterations: null
startup_token_warning: 100000
"""
ROUTED_ENGINE_YML = """\
provider_pool:
  providers:
    claude:
      models: [claude-sonnet-5-5, claude-opus-5-5, claude-haiku-5-5]
    codex:
      models: [gpt-6.1-sol, gpt-6-astra]
    copilot:
      models: [gpt-5.6-luna]
  backoff:
    initial_seconds: 300
    max_seconds: 21600
"""
ROUTED_ENGINE_YML_TAIL = """\
policymaker_session_ceilings:          # effort/time/turn caps apply to every provider; models is the legacy alias bound
  models: [claude-opus-5-5, claude-sonnet-5-5]
  efforts: [low, medium, high]
  max_turns: 150
  timeout_minutes: 90
context_ceilings:                # the Policymaker's policy/params.yml `context` never exceeds these
  input_tokens: 800000
"""
ROUTED_ROLES = ["orchestrator", "researcher", "benchmark", "implementation", "reviewer"]     # execution; policy: as shipped


def routed_fork_definitions(loop):
    """Rewrite the definitions of the loop `loop` (a copy of the real engine) into the routed fork's."""
    write(loop, "policy/params.yml", ROUTED_PARAMS)
    text = read(loop, "engine.yml")
    write(loop, "engine.yml", text.replace("author:", ROUTED_ENGINE_YML + "author:", 1) + ROUTED_ENGINE_YML_TAIL)
    profile = ("  write: []\n  tools: [Read, Grep, Glob]\n  effort: high\n  max_turns: 100\n  timeout_minutes: 120\n")
    write(loop, "execution/profiles.yml", "".join("%s:\n%s" % (r, profile) for r in ROUTED_ROLES))
    for role in ROUTED_ROLES:
        write(loop, "execution/roles/%s/SKILL.md" % role, "---\nname: %s\ndescription: a role\n---\nDo the work.\n" % role)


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

    def test_a_loop_on_the_routed_fork_moves_its_routing_to_aliases_and_passes_the_check_and_the_setup_validation(self):
        routed_fork_definitions(self.loop)
        code, report, err = self.run_check()
        self.assertEqual((code, report["status"], report["reasons"]), (0, "passes", []), err)
        params = yaml_of(self.loop, "policy/params.yml")
        self.assertNotIn("routing", params)
        self.assertNotIn("context", params)
        self.assertEqual(params["models"], {"default": {"provider": "claude", "model": "claude-sonnet-5-5"},
                                            "opus": {"provider": "claude", "model": "claude-opus-5-5"}})
        self.assertEqual(params["policymaker_session"]["model"], "opus")
        roles = dict(yaml_of(self.loop, "execution/profiles.yml"), **yaml_of(self.loop, "policy/profiles.yml"))
        self.assertEqual({role: p.get("model", "default") for role, p in roles.items()},
                         {"orchestrator": "opus", "researcher": "default", "benchmark": "default", "implementation": "default",
                          "reviewer": "default", "audit": "default", "evaluator": "opus", "evaluator-verifier": "default"})
        engine_yml = yaml_of(self.loop, "engine.yml")
        self.assertEqual([k for k in ("provider_pool", "context_ceilings", "policymaker_session_ceilings") if k in engine_yml], [])
        routing = {f["field"]: f["reason"] for f in report["fixes"] if f["field"].startswith("routing.")}
        self.assertEqual(sorted(routing), ["routing.tasks." + k for k in sorted(
            ["default", "implementation", "orchestrator", "researcher", "benchmark", "policymaker", "evaluator", "audit",
             "evaluator-verifier", "review", "reviewer"])])
        self.assertIn("codex gpt-6.1-sol", routing["routing.tasks.researcher"])
        self.assertIn("copilot gpt-5.6-luna", routing["routing.tasks.reviewer"])
        self.assertEqual(self.run_check()[1]["fixes"], [])
        git(self.loop, "add", "-A")
        git(self.loop, "commit", "-qm", "Perpetua engine update")
        git(self.loop, "tag", "setup-baseline")
        r = subprocess.run([sys.executable, os.path.join(".github", "loop", "setup_roles.py"), "validate", "--baseline",
                            "setup-baseline"], cwd=self.loop, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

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

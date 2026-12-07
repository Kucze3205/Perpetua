#!/usr/bin/env python3
"""Three-way update of a loop's engine copy, run in the loop repository.

The branch `perpetua/engine` holds the untouched engine as Perpetua shipped it: one commit per installed version,
the tree equal to the plugin's `engine/` (the loop root layout). An update merges the plugin's current engine into
HEAD with that commit as the merge base, so local changes (fork fixes, the Policymaker's definitions) survive and
only real collisions become conflicts.

  engine_update.py snapshot ENGINE_DIR             commit ENGINE_DIR as the base; prints the commit (setup uses it)
  engine_update.py merge ENGINE_DIR                merge into the work tree; prints a JSON report
  engine_update.py check                           policy check of the merged tree, repairing what its rules can; prints a
                                                   JSON report, exits 1 while a refusal is left
  engine_update.py mark                            tag HEAD (the published update) as the last engine update; prints it

`merge` leaves the result staged and uncommitted, with conflict markers in the files it lists. It never pushes.
A loop without `perpetua/engine` cannot be merged: snapshot its setup copy onto that branch first.
"""
import json
import os
import subprocess
import sys
import tempfile

BRANCH = "perpetua/engine"
IDENTITY = {"GIT_AUTHOR_NAME": "Perpetua", "GIT_AUTHOR_EMAIL": "perpetua@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "Perpetua", "GIT_COMMITTER_EMAIL": "perpetua@users.noreply.github.com"}
DEFINITIONS = ("execution/", "policy/", "engine.yml", "goal/")   # a change needs a new setup-baseline
MARK = "engine-update"      # the engine's rollback of policy/ never goes back past this commit (policy_rollback.MARK)


# The routed fork of ConnectWithLabview (decision #406): its own session runtime, tool broker, provider adapters, pool and
# credentials, which the engine never had. A three-way merge keeps them as the loop's own additions; the update removes
# them, with every test that imports one of them.
ROUTED_MODULES = ("role_runtime", "tool_broker", "provider_adapter", "provider_contract", "provider_pool", "provider_rpc",
                  "cloud_probe", "runtime_entry", "runtime_checkpoint", "runtime_store", "credential_store")
ROUTED = tuple(".github/loop/%s.py" % m for m in ROUTED_MODULES) + (
    ".github/loop/cloud-providers.json", ".github/workflows/routed-proof.yml", ".github/workflows/credential-maintenance.yml")
ROUTED_MARK = ".github/loop/role_runtime.py"      # a loop on the fork has it
ROUTED_SETTINGS = ("context_ceilings", "LOOP_BROKER_INTEGRATION")     # what the fork reads besides `provider_pool`; the policy
                                                                    # check, which removes them from engine.yml, names them too


def git(*args, env=None, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True, env=env)
    if check and r.returncode:
        sys.exit("git %s failed: %s" % (" ".join(args[:3]), r.stderr.strip()))
    return r.stdout.strip()


def rev(name):
    r = subprocess.run(["git", "rev-parse", "-q", "--verify", name + "^{commit}"], capture_output=True, text=True)
    return r.stdout.strip() or None


def version_of(tree_ish):
    r = subprocess.run(["git", "show", tree_ish + ":ENGINE_VERSION"], capture_output=True, text=True)
    return r.stdout.strip() or "unknown"


def snapshot(engine_dir, parent=None):
    """A commit whose tree is exactly engine_dir (LF line endings, no bytecode)."""
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
        git("-c", "core.autocrlf=input", "--work-tree", os.path.abspath(engine_dir), "add", "-A", "--", ".",
            ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc", env=env)
        tree = git("write-tree", env=env)
    version = open(os.path.join(engine_dir, "ENGINE_VERSION"), encoding="utf-8").read().strip()
    if parent and git("rev-parse", parent + "^{tree}") == tree:
        return parent
    return git("commit-tree", tree, *(["-p", parent] if parent else []), "-m", "Perpetua engine %s" % version,
               env=dict(os.environ, **IDENTITY))


def merge(engine_dir):
    if git("status", "--porcelain"):
        sys.exit("the work tree is not clean")
    if not os.path.isfile("ENGINE_VERSION"):
        sys.exit("no ENGINE_VERSION here: run this in the loop repository root")
    base = rev("origin/" + BRANCH) or rev(BRANCH)
    if not base:
        sys.exit("no `%s` branch: this loop predates it, or is not a Perpetua loop" % BRANCH)
    new = snapshot(engine_dir, parent=base)
    report = {"from": version_of(base), "to": version_of(new), "base": base, "snapshot": new}
    if new == base:
        report["status"] = "up-to-date"
        return report
    r = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--merge-base=" + base, "HEAD", new],
                       capture_output=True, text=True)
    if r.returncode not in (0, 1):
        sys.exit("git merge-tree failed: " + r.stderr.strip())
    lines = r.stdout.split("\n")
    merged = lines[0].strip()
    conflicts = []
    for line in lines[1:]:
        if not line.strip():
            break
        conflicts.append(line.strip())
    git("read-tree", "-m", "-u", "HEAD", merged)
    report["routed"] = drop_routed(conflicts)
    changed = git("diff", "--cached", "--name-only", "HEAD").split()
    report.update(status="conflicts" if conflicts else "merged", conflicts=sorted(set(conflicts)),
                  workflows=[p for p in changed if p.startswith(".github/workflows/")],
                  definitions=[p for p in changed if p.startswith(DEFINITIONS)],
                  engine=[p for p in changed if not p.startswith((".github/workflows/",) + DEFINITIONS)])
    return report


def drop_routed(conflicts):
    """Remove the routed fork from the merged tree (staged), when the loop is on it (its `role_runtime.py` is there):
    {"removed": the fork's files and every test naming one of its modules, "references": the other files under `.github/`
    that still name one of them or its settings, which the update edits by hand}. Another loop: nothing."""
    if not git("ls-files", "--", ROUTED_MARK):
        return {"removed": [], "references": []}
    words = r"\b(%s)\b" % "|".join(ROUTED_MODULES)
    tests = git("grep", "-lE", words, "--", ".github/loop/tests/", check=False).split()
    removed = sorted(p for p in set(git("ls-files", "--", *ROUTED).split()) | set(tests) if p not in conflicts)
    if removed:
        git("rm", "-q", "--", *removed)
    refs = git("grep", "-lE", r"\b(%s)\b" % "|".join(ROUTED_MODULES + ROUTED_SETTINGS), "--", ":(glob).github/**/*.py",
               ":(glob).github/**/*.yml", ":(glob).github/**/*.sh", ":(exclude).github/loop/policy_check.py", check=False).split()
    return {"removed": removed, "references": sorted(refs)}


def check():
    """The policy check of the engine now in the work tree, in repairing mode: the fixes made (to the files, unstaged),
    the files they changed (for the setup-baseline question) and the reasons still refusing."""
    r = subprocess.run([sys.executable, os.path.join(".github", "loop", "policy_check.py"), "--fix"],
                       capture_output=True, text=True)
    try:
        result = json.loads(r.stdout)
    except ValueError:
        sys.exit("the policy check did not run: " + (r.stderr.strip() or r.stdout.strip()))
    result["status"] = "refused" if result["reasons"] else "passes"
    result["definitions"] = sorted({fix["file"] for fix in result["fixes"]})
    return result


def mark():
    """Tag HEAD, the update as published on the default branch, as the last engine update; returns the commit."""
    git("tag", "-f", MARK, "HEAD")
    return rev(MARK)


def main(argv):
    if len(argv) >= 2 and argv[0] == "snapshot":
        print(snapshot(argv[1], parent=rev("origin/" + BRANCH) or rev(BRANCH)))
    elif len(argv) >= 2 and argv[0] == "merge":
        print(json.dumps(merge(argv[1]), indent=2))
    elif argv[:1] == ["check"]:
        report = check()
        print(json.dumps(report, indent=2))
        sys.exit(1 if report["reasons"] else 0)
    elif argv[:1] == ["mark"]:
        print(mark())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])

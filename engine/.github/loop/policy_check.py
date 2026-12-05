"""The policy check: does this `policy/` work with this engine. Only the engine can answer, since only it knows what it reads.

The check is its rules. A rule is one function `rule(cwd, activation)` that returns why the managed definitions in the tree
`cwd` are refused (empty: accepted); `cwd` is any checkout - the current one, a merge candidate, a state from history -
and `activation` says the definitions are about to become the active ones. A new rule is one more entry in RULES: the
callers ask `reasons()` and never name a rule. A rule that can also repair what it finds may carry a repair of its own
next to it; the check itself only reports.
"""
import contextlib
import filecmp
import json
import os
import shlex
import shutil
import tempfile

import check_results
import common as c
import iteration as it
import iteration_start as start
import managed_resources as resources
import session_context
import session_inputs
import session_startup


def unknown_params(cwd, activation):
    """Fields of `policy/params.yml` the engine does not read. It holds only the engine's knobs, those with a default in
    `common.PARAMS_DEFAULTS`; the policy keeps its own knobs in its own files in `policy/`."""
    data = c.load_yaml(os.path.join(cwd, resources.PARAMS))
    if not isinstance(data, dict):
        raise ValueError("%s must be a mapping of the engine's fields" % resources.PARAMS)
    return ["%s: `%s` is not read by the engine; keep the policy's own knobs in its own files in %s/"
            % (resources.PARAMS, field, resources.ROOT) for field in unknown_fields(data, c.PARAMS_DEFAULTS, "")]


def unknown_fields(data, known, prefix):
    """The dotted paths of the fields of `data` that `known` (the defaults at this level) lacks. Inside an unknown section
    (`known` None) every leaf is one field, so `context: {foo: 1}` names `context.foo`; a map of PARAMS_MAPS takes any key."""
    for key, value in data.items():
        path = prefix + str(key)
        if known is not None and key in known:
            if isinstance(value, dict) and isinstance(known[key], dict) and path not in c.PARAMS_MAPS:
                yield from unknown_fields(value, known[key], path + ".")
        elif isinstance(value, dict) and value:
            yield from unknown_fields(value, None, path + ".")      # each field of an unknown section, as it would be removed
        else:
            yield path


def shaper(cwd, activation):
    """Why the shaper in `cwd` cannot write a task graph: unset, without an execution profile, skill or command."""
    return [e for e in [resources.shaper_error(cwd)] if e]


def layer_rules(cwd, activation):
    """What the active `policy/layer-rules.py` refuses in the definitions of `cwd`. Raises PolicyScriptError."""
    return it.policy_errors("layer-rules.py", resources.layer_facts(cwd, activation))


def script_outputs(cwd, activation):
    """What the engine would refuse in what the policy scripts of `cwd` print, and in the task graph a script shaper's command
    writes: each runs as the engine runs it (without the token, within its time and output limits) on facts the engine
    builds for a loop that has not closed an iteration yet, and its output meets the very rule the run of an iteration
    applies. This checks that the engine runs what the policy holds, not what it decides: a script that fails only on
    real data fails the iteration that runs it, as before. Nothing is written to the loop. While the checks are planned
    (`check_results.planning`) the scripts are recorded, and their stand-in output is no reason."""
    active = os.path.join(os.getcwd(), resources.ROOT, "layer-rules.py")
    found = []

    def judged(check, *args):
        try:
            return check(*args)
        except it.PolicyScriptError as error:
            found.append(str(error))

    with inside(cwd):
        judged(trigger_output)
        staged = judged(state_output)
        judged(startup_output)
        judged(graph_rules_output)
        own = os.path.join(resources.ROOT, "layer-rules.py")
        if os.path.isfile(own) and not (os.path.isfile(active) and filecmp.cmp(own, active, shallow=False)):
            # a changed `layer-rules.py` judges the next change: its answer is checked here, its verdict by `layer_rules` then
            judged(it.policy_errors, "layer-rules.py", resources.layer_facts(".", activation))
        found += judged(shaper_output, staged or {}) or []
    return [] if check_results.planned() else list(dict.fromkeys(found))      # a script shaper's graph meets graph-rules again


@contextlib.contextmanager
def inside(cwd):
    """Run in the tree `cwd`: the engine reads its params, profiles and policy scripts from there."""
    here = os.getcwd()
    os.chdir(cwd)
    try:
        yield
    finally:
        os.chdir(here)


def shaper_role():
    """The shaper `policy/params.yml` names, when it has a profile (None: `shaper` reports why not)."""
    shaper = c.load_yaml(resources.PARAMS).get("shaper")
    return shaper if isinstance(shaper, str) and shaper in c.profiles() else None


def sample_state():
    """The snapshot the shaper and the Policymaker are staged with (`iteration.build_state`), as a loop that has closed no
    iteration and has no open request, session or audit would hold it."""
    cfg = c.cfg()
    goal, gate = it.read_text("goal/goal.md"), it.read_text("goal/gate.yml")
    return {"schema_version": 1, "iteration": 1, "engine_version": c.engine_version(), "policy_rev": None, "evaluator_rev": None,
            "goal": {"text": goal, "gate_accepted": gate is not None, "gate": gate}, "policy_params": c.params(),
            "engine_params": cfg["params"], "limits": cfg["limits"], "gate": cfg["gate"],
            "owner_requests": {"open": [], "recently_closed": []}, "no_progress": 0, "policymaker_sessions": [],
            "outboxes": [], "audit_report": None, "audit_rev": None, "iterations": [], "startup_notices": []}


def trigger_output():
    """`policymaker-trigger.py` on the facts of the start of an iteration (`iteration_start.policymaker_due`)."""
    start.trigger_reason(it.run_policy_script("policymaker-trigger.py", {
        "iteration": 1, "no_progress": 0, "triggers": c.params()["policymaker_triggers"], "audit_changed": False,
        "new_outboxes": [], "startup_pending": False}))


def state_output():
    """What `session-state.py` stages for the shaper (the Policymaker when no shaper is set) on the sample state, as
    {path under `.session/`: value}; empty: no script."""
    out = it.run_policy_script("session-state.py", {
        "role": shaper_role() or "policymaker", "state": sample_state(), "outboxes": [], "full": True, "checkout": "",
        "records": [], "reports": []}, max_bytes=session_context.STATE_BYTES)
    if out is None:
        return {}
    files, loop_state = session_context.accepted(out)
    return dict(files, **({"loop-state.json": loop_state} if loop_state is not None else {}))


def startup_output():
    """`session-startup.py` on the facts of a session shown its task and its role's skill (`session_startup.settle`)."""
    documents = {".session/issue.md": "A sample task.\n", ".session/role/SKILL.md": "---\nname: sample\n---\nA sample role.\n"}
    out = it.run_policy_script("session-startup.py", {
        "role": shaper_role() or "policymaker", "model": "default", "limit": c.params()["startup_token_warning"],
        "shaper": True, "declared": None, "defaults": [], "fixed": sorted(documents), "documents": documents, "problems": [],
        "contract": "", "prompt": "", "pending_notices": []}, max_bytes=session_startup.STARTUP_BYTES)
    if out is not None:
        session_startup.accepted(out, documents)


def graph_rules_output():
    """`graph-rules.py` on a one-task graph of the shaper (`iteration.validate_tasks`)."""
    role = shaper_role()
    if role:
        it.policy_errors("graph-rules.py", {
            "tasks": [{"id": "sample", "title": "A sample task", "role": role, "body": "A sample task."}], "ordered": False,
            "taken": [], "roles": {name: profile["layer"] for name, profile in c.profiles().items()}})


def shaper_output(staged):
    """A script shaper's command runs on a copy of the tree with the `.session/` inputs a shaper is staged with (`staged`:
    what `session-state.py` gave it, and the capabilities), within its session's time; the `.session/tasks.json` it leaves
    meets the task-graph rules of the run of an iteration (`iteration.validate_tasks`). A graph longer than the engine
    reads of a bundle's output (`check_results.HEAD`) is not judged here: the iteration reads it whole."""
    role = shaper_role()
    profile = c.profiles().get(role) if role else None
    if not profile or profile.get("agent") is not False or not profile.get("command"):
        return []
    bundle = tempfile.mkdtemp(prefix="shaper-command-")
    try:
        tree = os.path.join(bundle, "tree")
        shutil.copytree(".", tree, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        os.makedirs(os.path.join(tree, ".session"), exist_ok=True)
        for path, value in dict(staged, **{"capabilities.json": session_inputs.capabilities()}).items():
            session_context.write(os.path.join(tree, ".session"), path, value)
        with open(os.path.join(bundle, "run.sh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write('cd "$(dirname "$0")/tree" && bash -c %s >/dev/null 2>&1 && cat .session/tasks.json\n'
                     % shlex.quote(profile["command"]))
        ceiling = c.params()["ceilings"]["job_minutes"]
        minutes = min(int(profile.get("timeout_minutes") or ceiling), ceiling)
        out = check_results.run_bundle(bundle, minutes, "script shaper %s" % role, keep=check_results.HEAD)
    finally:
        shutil.rmtree(bundle, ignore_errors=True)
    code, text = check_results.script_output("shaper command", out, check_results.HEAD)
    if code != "0":
        return ["script shaper `%s`: its command exited with %s or wrote no `.session/tasks.json`" % (role, code)]
    if len(text) >= check_results.HEAD:
        return []
    try:
        doc = json.loads(text)
    except ValueError:
        return ["script shaper `%s`: `.session/tasks.json` is not JSON" % role]
    return ["script shaper `%s`: `.session/tasks.json`: %s" % (role, e) for e in it.validate_tasks(doc)]


RULES = [unknown_params, shaper, layer_rules, script_outputs]


def reasons(cwd=".", activation=False):
    """Why the definitions in `cwd` do not work with this engine, every rule's reasons in order (empty: the check passes).
    Raises ValueError for a catalog or params that cannot be read and PolicyScriptError for an invalid answer of a policy
    script."""
    return [reason for rule in RULES for reason in rule(cwd, activation)]

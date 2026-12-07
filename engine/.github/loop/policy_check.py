"""The policy check: does this `policy/` work with this engine. Only the engine can answer, since only it knows what it reads.

The check is its rules. A rule is one function `rule(cwd, activation)` that returns why the managed definitions in the tree
`cwd` are refused (empty: accepted); `cwd` is any checkout - the current one, a merge candidate, a state from history -
and `activation` says the definitions are about to become the active ones. A new rule is one more entry in RULES: the
callers ask `reasons()` and never name a rule. A rule that can also repair what it finds may carry a repair of its own
in REPAIRS; `fix()` runs those repairs, `reasons()` only reports.
"""
import contextlib
import filecmp
import json
import os
import re
import shlex
import shutil
import tempfile

import check_results
import common as c
import iteration as it
import iteration_start as start
import managed_resources as resources
import model_alias
import provider_models
import session_context
import session_inputs
import session_provider
import session_startup

PURPOSE = "policy check: policy script"      # what the check's runs are named: the owner tells them from an iteration's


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


def remove_unknown_params(cwd):
    """The repair of `unknown_params`: delete each unknown field's lines from `policy/params.yml` and leave every other
    line (comments, order, indentation) as it is. A section left empty goes too. A field the lines do not show as
    `key:` in block style (flow style, quoted key) stays, and the rule keeps refusing it. Returns the fixes."""
    path = os.path.join(cwd, resources.PARAMS)
    data = c.load_yaml(path)
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    fixes = []
    for field in list(unknown_fields(data, c.PARAMS_DEFAULTS, "")):
        value = data
        for key in field.split("."):
            value = {str(k): v for k, v in value.items()}[key]
        if remove_field(lines, field.split(".")):
            fixes.append({"file": resources.PARAMS, "field": field, "value": value,
                          "reason": "`%s` is not read by the engine" % field})
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(lines))
    return fixes


def remove_field(lines, keys):
    """Delete the block of the field `keys` (a path of keys) from `lines`, then every parent left without a field.
    False, `lines` untouched, when a parent is not written as a block-style `key:` line."""
    def indent_of(line):
        return len(line) - len(line.lstrip(" "))
    spans, start, end = [], 0, len(lines)
    for depth, key in enumerate(keys):
        found = next((i for i in range(start, end) if re.match(r" *%s:(\s|$)" % re.escape(key), lines[i])), None)
        if found is None:
            return False
        if depth < len(keys) - 1 and lines[found].split(":", 1)[1].split("#")[0].strip():
            return False                                    # `limits: {a: 1}`: the section is written inline
        stop = found + 1
        while stop < end and (not lines[stop].strip() or indent_of(lines[stop]) > indent_of(lines[found])):
            stop += 1
        while lines[stop - 1].strip() == "" and stop > found + 1:
            stop -= 1                                       # blank lines after the block are not its own
        spans.append((found, stop))
        start, end = found + 1, stop
    found, stop = spans.pop()
    del lines[found:stop]
    removed = stop - found
    while spans:
        found, stop = spans.pop()
        stop -= removed
        if any(l.strip() and not l.lstrip().startswith("#") for l in lines[found + 1:stop]):
            break
        del lines[found:stop]
        removed += stop - found
    return True


def pair(model, provider="claude"):
    return "{provider: %s, model: %s}" % (provider, model)


def block(lines, key):
    """(header, stop) of the top-level block-style `key:` in `lines`: its line and the line after its last field.
    None when there is no such block (missing, or written inline)."""
    header = next((i for i, l in enumerate(lines) if re.match(r"%s:\s*(#.*)?$" % re.escape(key), l)), None)
    if header is None:
        return None
    stop = header + 1
    while stop < len(lines) and (not lines[stop].strip() or lines[stop].startswith(" ")):
        stop += 1
    while lines[stop - 1].strip() == "" and stop > header + 1:
        stop -= 1
    return header, stop


def rewrite_value(lines, key, field, old, new):
    """In the block `key`, replace the plain scalar `old` of `field` by `new`; the indentation and comment stay."""
    span = block(lines, key)
    for i in range(*(span or (0, 0))):
        text = lines[i].rstrip("\r\n")
        m = re.match(r"( +%s: *)(['\"]?)%s\2( *(#.*)?)$" % (re.escape(field), re.escape(old)), text)
        if m:
            lines[i] = m.group(1) + new + m.group(3) + lines[i][len(text):]
            return True
    return False


def add_field(lines, key, field, value):
    """Add `field: value` as the last field of the block `key`, or at the end of the file in a new block `key`.
    False: `key` is there but not as a block."""
    span = block(lines, key)
    if span is None:
        if any(l.startswith(key + ":") for l in lines):
            return False
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines += ["%s:\n" % key, "  %s: %s\n" % (field, value)]
        return True
    first = next((l for l in lines[span[0] + 1:span[1]] if l.strip()), "  ")
    lines.insert(span[1], "%s%s: %s\n" % (" " * (len(first) - len(first.lstrip(" "))), field, value))
    return True


LEGACY_POLICYMAKER = ("the engine does not read it: the Policymaker sets its own model in `policymaker_session.model` of %s, "
                      "its other limits only the job's" % resources.PARAMS)
ROUTED = "the routed mode of a loop's fork is not the engine's: a session runs on its provider's own CLI (decision #406)"


def drop_legacy_engine_yml(cwd):
    """`policymaker.model`, `policymaker_session_ceilings` and the routed fork's `provider_pool` and `context_ceilings` are
    not read from `engine.yml`: remove them, the rest of the file untouched. Returns the fixes and the Policymaker's model
    the file named (None: none)."""
    path = os.path.join(cwd, "engine.yml")
    data = c.load_yaml(path)
    gone = [(f, v, why) for f, v, why in (("policymaker.model", (data.get("policymaker") or {}).get("model"), LEGACY_POLICYMAKER),
                                          ("policymaker_session_ceilings", data.get("policymaker_session_ceilings"), LEGACY_POLICYMAKER),
                                          ("provider_pool", data.get("provider_pool"), ROUTED),
                                          ("context_ceilings", data.get("context_ceilings"), ROUTED))
            if v is not None]
    if not gone:
        return [], None
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    fixes = [{"file": "engine.yml", "field": f, "value": v, "reason": why} for f, v, why in gone if remove_field(lines, f.split("."))]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(lines))
    model = (data.get("policymaker") or {}).get("model")
    return fixes, model if isinstance(model, str) and model else None


def migrate_models(cwd):
    """The repair of `model_aliases` for a loop from before an alias was a provider + model pair. Every model stays what
    it was; only where it is set changes. A bare-model alias becomes a `claude` pair. A model id in
    `policymaker_session.model` becomes the alias of that model (a new alias, named like the id, when none has it); so does
    the Policymaker's model of the old `engine.yml` when the policy names none, and `engine.yml` loses it and the owner
    ceilings. The routed fork's `routing.tasks` moves before the Policymaker's model (`migrate_routing`). What cannot be edited line by line (an inline `models: {..}`) stays, and the rule keeps refusing it."""
    fixes, legacy = drop_legacy_engine_yml(cwd)
    path = os.path.join(cwd, resources.PARAMS)
    data = c.load_yaml(path)
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    models = data["models"] if isinstance(data.get("models"), dict) else None
    for alias, model in list((models or {}).items()):
        if isinstance(model, str) and model and rewrite_value(lines, "models", str(alias), model, pair(model)):
            models[alias] = {"provider": "claude", "model": model}
            fixes.append({"file": resources.PARAMS, "field": "models.%s" % alias, "value": model,
                          "reason": "a model alias is a provider + model pair: `%s`" % pair(model)})
    session = data.get("policymaker_session") if isinstance(data.get("policymaker_session"), dict) else {}
    named = session.get("model") if isinstance(session.get("model"), str) and session.get("model") else None
    routing = data.get("routing") if isinstance(data.get("routing"), dict) else {}
    if isinstance(routing.get("tasks"), dict):
        models, named = migrate_routing(cwd, lines, routing["tasks"], models, named, fixes)
    model = named or legacy
    known = models if models is not None else c.PARAMS["models"]
    if model and model not in known:                                # a model id, not yet an alias
        models, alias = alias_of(lines, models, {"provider": "claude", "model": model}, "the Policymaker's model", fixes)
        if alias and (named or alias != c.PARAMS["policymaker_session"]["model"]):
            done = rewrite_value(lines, "policymaker_session", "model", named, alias) if named else add_field(lines, "policymaker_session", "model", alias)
            if done:
                fixes.append({"file": resources.PARAMS, "field": "policymaker_session.model", "value": model,
                              "reason": "the Policymaker names a model alias: `%s`" % alias})
    if any(f["file"] == resources.PARAMS for f in fixes):
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("".join(lines))
    return fixes


def alias_of(lines, models, entry, whose, fixes):
    """(models, the alias of the provider + model pair `entry` under `models`), adding one named like the model when none
    has it; the alias None when it cannot be added. `models` None: the engine's, which the policy's own then replace."""
    known = models if models is not None else c.PARAMS["models"]
    alias = next((k for k, v in known.items() if isinstance(v, dict) and (v.get("provider"), v.get("model")) == (entry["provider"], entry["model"])), None)
    if alias is not None:
        return models, alias
    if models is None:
        for k, v in c.PARAMS["models"].items():
            add_field(lines, "models", k, pair(v["model"], v["provider"]))
        models = {k: dict(v) for k, v in c.PARAMS["models"].items()}
    if not add_field(lines, "models", entry["model"], pair(entry["model"], entry["provider"])):
        return models, None
    models[entry["model"]] = dict(entry)
    fixes.append({"file": resources.PARAMS, "field": "models.%s" % entry["model"], "value": pair(entry["model"], entry["provider"]),
                  "reason": "an alias for %s `%s`" % (whose, entry["model"])})
    return models, entry["model"]


def migrate_routing(cwd, lines, tasks, models, named, fixes):
    """The routed fork's `routing.tasks` (decision #406) in the shape of the engine: each class's first candidate of a
    provider this loop has becomes a model alias, which the roles of that class name in their profiles (a role of the
    catalog without a class of its own is in `default`) and the Policymaker in `policymaker_session.model`; the class leaves the params. The
    other candidates are dropped, each named in the class's fix: a session runs on one provider to its end, and only the
    owner adds a provider. A class with no such candidate leaves its roles as they are. Returns (models, named)."""
    roles = {role: p for role, p in resources.role_profiles(cwd).items() if p.get("agent") is not False}
    for cls, candidates in tasks.items():
        candidates = [x for x in candidates if isinstance(x, dict)] if isinstance(candidates, list) else []
        first = next((x for x in candidates if x.get("provider") in session_provider.PROVIDERS and isinstance(x.get("model"), str)), None)
        alias = None
        if first:
            models, alias = alias_of(lines, models, {"provider": first["provider"], "model": first["model"]}, "routing class `%s`" % cls, fixes)
        members = ["policymaker"] if cls == "policymaker" else [r for r in roles if r == cls or (cls == "default" and r not in tasks)]
        moved = []
        for role in members if alias else ():
            if role == "policymaker":
                done = (rewrite_value(lines, "policymaker_session", "model", named, alias) if named
                        else alias == c.PARAMS["policymaker_session"]["model"] or add_field(lines, "policymaker_session", "model", alias))
                named = alias if done else named
            else:
                done = name_alias(cwd, role, roles[role], alias, fixes)
            moved += [role] if done else []
        where = ("alias `%s` (%s), named by %s" % (alias, pair(first["model"], first["provider"]), ", ".join(moved) or
                                                     "no role (a task's `route:%s` label is `model:%s` now)" % (cls, alias))
                 if alias else "no candidate of a provider this loop has: its roles keep their model")
        dropped = ", ".join("%s %s" % (x.get("provider"), x.get("model")) for x in candidates if x is not first)
        fixes.append({"file": resources.PARAMS, "field": "routing.tasks.%s" % cls, "value": candidates,
                      "reason": "%s; dropped candidates: %s" % (where, dropped or "none")})
    remove_field(lines, ["routing", "tasks"])
    return models, named


def name_alias(cwd, role, profile, alias, fixes):
    """Make the profile of `role` name the model alias `alias` (no line when it is `default` and the profile names none)."""
    old = profile.get("model")
    if (old or "default") == alias:
        return True
    path = os.path.join(cwd, profile["layer"], "profiles.yml")
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    if not (rewrite_value(lines, role, "model", old, alias) if isinstance(old, str) else add_field(lines, role, "model", alias)):
        return False
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(lines))
    fixes.append({"file": "%s/profiles.yml" % profile["layer"], "field": "%s.model" % role, "value": old,
                  "reason": "the role names the model alias `%s`" % alias})
    return True


def shaper(cwd, activation):
    """Why the shaper in `cwd` cannot write a task graph: unset, without an execution profile, skill or command."""
    return [e for e in [resources.shaper_error(cwd)] if e]


def layer_rules(cwd, activation):
    """What the active `policy/layer-rules.py` refuses in the definitions of `cwd`. Raises PolicyScriptError."""
    return it.policy_errors("layer-rules.py", resources.layer_facts(cwd, activation), purpose=PURPOSE)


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
            judged(it.policy_errors, "layer-rules.py", resources.layer_facts(".", activation), PURPOSE)
        found += judged(shaper_output, staged or {}) or []
    return [] if check_results.planned() else list(dict.fromkeys(found))      # a script shaper's graph meets graph-rules again


def named_aliases(cwd):
    """(where, alias, the policy's aliases) for every role of `cwd` that names a model alias: the profile of each agent role
    (`default` when it names none) and the Policymaker's session."""
    own = c.load_yaml(os.path.join(cwd, resources.PARAMS))
    params = c.merged(c.PARAMS, own)
    models = own["models"] if isinstance(own.get("models"), dict) else params["models"]     # as `common.params`: the policy's
                                                                                            # aliases replace the engine's
    named = [("policymaker_session.model", params["policymaker_session"].get("model") or "default")]
    named += [("role `%s`" % role, p.get("model") or "default") for role, p in resources.role_profiles(cwd).items() if p.get("agent") is not False]
    return [(where, alias, models) for where, alias in named]


def model_aliases(cwd, activation):
    """Every model alias a role names that is no provider + model pair of a provider this loop has. The same test as at a
    session's start, so what the merge accepts starts."""
    return ["%s: %s" % (where, r) for where, alias, models in named_aliases(cwd) for r in [model_alias.refusal(alias, models)] if r]


def available_models(cwd, activation):
    """Every model alias a role names whose model is not on its provider's list of the models it has now, as the last of
    its sessions kept it (`provider_models`). A provider without a list is not checked here: its sessions' start is."""
    return ["%s: %s" % (where, r) for where, alias, models in named_aliases(cwd) if not model_alias.refusal(alias, models)
            for r in [provider_models.refusal(alias, models[alias])] if r]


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
            "outboxes": [], "audit_report": None, "audit_rev": None, "iterations": [], "startup_notices": [],
            "provider_models": provider_models.lists()}


def trigger_output():
    """`policymaker-trigger.py` on the facts of the start of an iteration (`iteration_start.policymaker_due`)."""
    start.trigger_reason(it.run_policy_script("policymaker-trigger.py", {
        "iteration": 1, "no_progress": 0, "triggers": c.params()["policymaker_triggers"], "audit_changed": False,
        "new_outboxes": [], "startup_pending": False}, purpose=PURPOSE))


def state_output():
    """What `session-state.py` stages for the shaper (the Policymaker when no shaper is set) on the sample state, as
    {path under `.session/`: value}; empty: no script."""
    out = it.run_policy_script("session-state.py", {
        "role": shaper_role() or "policymaker", "state": sample_state(), "outboxes": [], "full": True, "checkout": "",
        "records": [], "reports": []}, max_bytes=session_context.STATE_BYTES, purpose=PURPOSE)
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
        "contract": "", "prompt": "", "pending_notices": []}, max_bytes=session_startup.STARTUP_BYTES,
        purpose=PURPOSE)
    if out is not None:
        session_startup.accepted(out, documents)


def graph_rules_output():
    """`graph-rules.py` on a one-task graph of the shaper (`iteration.validate_tasks`)."""
    role = shaper_role()
    if role:
        it.policy_errors("graph-rules.py", {
            "tasks": [{"id": "sample", "title": "A sample task", "role": role, "body": "A sample task."}], "ordered": False,
            "taken": [], "roles": {name: profile["layer"] for name, profile in c.profiles().items()}}, purpose=PURPOSE)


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
        out = check_results.run_bundle(bundle, minutes, "policy check: script shaper %s" % role, keep=check_results.HEAD)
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


RULES = [unknown_params, shaper, layer_rules, script_outputs, model_aliases, available_models]
NEEDS_GITHUB = (layer_rules, script_outputs)       # rules that run a policy script in the tokenless job: not where there is no running loop
# rule -> repair(cwd) -> fixes, each {"file", "field", "value", "reason"}; they run in this order: the models first, which
# move the routed fork's `routing` before the unknown fields go
REPAIRS = {model_aliases: migrate_models, unknown_params: remove_unknown_params}


def reasons(cwd=".", activation=False, skip=()):
    """Why the definitions in `cwd` do not work with this engine, every rule's reasons in order (empty: the check passes).
    Raises ValueError for a catalog or params that cannot be read and PolicyScriptError for an invalid answer of a policy
    script. `skip`: rules left out."""
    return [reason for rule in RULES if rule not in skip for reason in rule(cwd, activation)]


def fix(cwd=".", activation=False, skip=()):
    """Run the repair of every rule that has one, then the check: (the fixes made, the reasons still refusing). The
    files of `cwd` change only here."""
    fixes = [fx for repair in REPAIRS.values() for fx in repair(cwd)]
    return fixes, reasons(cwd, activation, skip)


def session_reasons(cwd="."):
    """The Policymaker's check in its session: every rule, at the activation of the boundary merge (`policy_apply`), whose
    policy scripts run on this machine (`check_results.local_runs`): the session has no GitHub token and no tokenless job."""
    with check_results.local_runs():
        return reasons(cwd, True)


if __name__ == "__main__":
    # `--session`: the Policymaker's command (`python3 "$RUNNER_TEMP/trusted/policy_check.py" --session`): one line per reason,
    # exit 1 when refused, 0 when it passes. An unreadable params file is one reason.
    import json
    import sys
    if "--session" in sys.argv[1:]:
        import yaml
        try:
            refused = session_reasons()
        except (ValueError, yaml.YAMLError, it.PolicyScriptError) as error:
            refused = [" ".join(str(error).split())]
        print("\n".join(refused) if refused else "The policy check passes.")
        sys.exit(1 if refused else 0)
    # The engine update runs this (`--fix`), which pauses the loop: no tokenless job runs, so NEEDS_GITHUB is skipped.
    # Starting an iteration runs the whole check.
    skip = NEEDS_GITHUB
    done, left = fix(skip=skip) if "--fix" in sys.argv[1:] else ([], reasons(skip=skip))
    print(json.dumps({"fixes": done, "reasons": left, "skipped": [rule.__name__ for rule in skip]}, indent=2, default=str))
    sys.exit(1 if left else 0)

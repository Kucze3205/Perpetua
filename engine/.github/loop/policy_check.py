"""The policy check: does this `policy/` work with this engine. Only the engine can answer, since only it knows what it reads.

The check is its rules. A rule is one function `rule(cwd, activation)` that returns why the managed definitions in the tree
`cwd` are refused (empty: accepted); `cwd` is any checkout - the current one, a merge candidate, a state from history -
and `activation` says the definitions are about to become the active ones. A new rule is one more entry in RULES: the
callers ask `reasons()` and never name a rule. A rule that can also repair what it finds may carry a repair of its own
in REPAIRS; `fix()` runs those repairs, `reasons()` only reports.
"""
import os
import re

import common as c
import iteration as it
import managed_resources as resources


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


def shaper(cwd, activation):
    """Why the shaper in `cwd` cannot write a task graph: unset, without an execution profile, skill or command."""
    return [e for e in [resources.shaper_error(cwd)] if e]


def layer_rules(cwd, activation):
    """What the active `policy/layer-rules.py` refuses in the definitions of `cwd`. Raises PolicyScriptError."""
    return it.policy_errors("layer-rules.py", resources.layer_facts(cwd, activation))


RULES = [unknown_params, shaper, layer_rules]
NEEDS_GITHUB = (layer_rules,)       # rules that run a policy script in the tokenless job: not where there is no running loop
REPAIRS = {unknown_params: remove_unknown_params}       # rule -> repair(cwd) -> fixes, each {"file", "field", "value", "reason"}


def reasons(cwd=".", activation=False, skip=()):
    """Why the definitions in `cwd` do not work with this engine, every rule's reasons in order (empty: the check passes).
    Raises ValueError for a catalog or params that cannot be read and PolicyScriptError for an invalid answer of a policy
    script. `skip`: rules left out."""
    return [reason for rule in RULES if rule not in skip for reason in rule(cwd, activation)]


def fix(cwd=".", activation=False, skip=()):
    """Run the repair of every rule that has one, then the check: (the fixes made, the reasons still refusing). The
    files of `cwd` change only here."""
    fixes = [fx for rule in RULES if rule in REPAIRS for fx in REPAIRS[rule](cwd)]
    return fixes, reasons(cwd, activation, skip)


if __name__ == "__main__":
    # The command line is for the engine update, which pauses the loop: no tokenless job runs, so NEEDS_GITHUB is skipped.
    # Starting an iteration runs the whole check.
    import json
    import sys
    skip = NEEDS_GITHUB
    done, left = fix(skip=skip) if "--fix" in sys.argv[1:] else ([], reasons(skip=skip))
    print(json.dumps({"fixes": done, "reasons": left, "skipped": [rule.__name__ for rule in skip]}, indent=2, default=str))
    sys.exit(1 if left else 0)

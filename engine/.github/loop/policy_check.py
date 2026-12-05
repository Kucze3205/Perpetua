"""The policy check: does this `policy/` work with this engine. Only the engine can answer, since only it knows what it reads.

The check is its rules. A rule is one function `rule(cwd, activation)` that returns why the managed definitions in the tree
`cwd` are refused (empty: accepted); `cwd` is any checkout - the current one, a merge candidate, a state from history -
and `activation` says the definitions are about to become the active ones. A new rule is one more entry in RULES: the
callers ask `reasons()` and never name a rule.
"""
import os

import common as c
import iteration as it
import managed_resources as resources


def unknown_params(cwd, activation):
    """Fields of `policy/params.yml` the engine does not read. It holds only the engine's knobs, those with a default in
    `common.PARAMS_DEFAULTS`; the policy keeps its own knobs in its own files in `policy/`."""
    data = c.load_yaml(os.path.join(cwd, resources.PARAMS))
    return ["%s: `%s` is not read by the engine; keep the policy's own knobs in its own files in %s/"
            % (resources.PARAMS, field, resources.ROOT) for field in _unknown(data, c.PARAMS_DEFAULTS, "")]


def _unknown(data, known, prefix):
    for key, value in data.items():
        path = prefix + str(key)
        if known is not None and key in known:
            if isinstance(value, dict) and isinstance(known[key], dict) and path not in c.PARAMS_MAPS:
                yield from _unknown(value, known[key], path + ".")
        elif isinstance(value, dict) and value:
            yield from _unknown(value, None, path + ".")      # each field of an unknown section, as it would be removed
        else:
            yield path


def shaper(cwd, activation):
    return [e for e in [resources.shaper_error(cwd)] if e]


def layer_rules(cwd, activation):
    """What the active `policy/layer-rules.py` refuses in the definitions of `cwd`. Raises PolicyScriptError."""
    return it.policy_errors("layer-rules.py", resources.layer_facts(cwd, activation))


RULES = [unknown_params, shaper, layer_rules]


def reasons(cwd=".", activation=False):
    """Why the definitions in `cwd` do not work with this engine, every rule's reasons in order (empty: the check passes).
    Raises ValueError for a catalog that cannot be read and PolicyScriptError for an invalid answer of a policy script."""
    return [reason for rule in RULES for reason in rule(cwd, activation)]

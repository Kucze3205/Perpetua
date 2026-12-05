"""The policy check: does this `policy/` work with this engine. Only the engine can answer, since only it knows what it reads.

The check is its rules. A rule is one function `rule(cwd, activation)` that returns why the managed definitions in the tree
`cwd` are refused (empty: accepted); `cwd` is any checkout - the current one, a merge candidate, a state from history -
and `activation` says the definitions are about to become the active ones. A new rule is one more entry in RULES: the
callers ask `reasons()` and never name a rule. A rule that can also repair what it finds may carry a repair of its own
next to it; the check itself only reports.
"""
import os

import common as c
import iteration as it
import managed_resources as resources
import model_alias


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


def model_aliases(cwd, activation):
    """Every model alias a role names that is no provider + model pair of a provider this loop has: the profile of each
    agent role of `cwd` (`default` when it names none) and the Policymaker's session. The same test as at a session's
    start, so what the merge accepts starts."""
    own = c.load_yaml(os.path.join(cwd, resources.PARAMS))
    params = c.merged(c.PARAMS, own)
    models = own["models"] if isinstance(own.get("models"), dict) else {}      # the policy's aliases replace the engine's
    named = [("policymaker_session.model", params["policymaker_session"].get("model") or "default")]
    named += [("role `%s`" % role, p.get("model") or "default") for role, p in resources.role_profiles(cwd).items() if p.get("agent") is not False]
    return ["%s: %s" % (where, r) for where, alias in named for r in [model_alias.refusal(alias, models)] if r]


RULES = [unknown_params, shaper, layer_rules, model_aliases]


def reasons(cwd=".", activation=False):
    """Why the definitions in `cwd` do not work with this engine, every rule's reasons in order (empty: the check passes).
    Raises ValueError for a catalog or params that cannot be read and PolicyScriptError for an invalid answer of a policy
    script."""
    return [reason for rule in RULES for reason in rule(cwd, activation)]

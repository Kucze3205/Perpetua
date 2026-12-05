"""The Policymaker's session profile: its fixed permissions from `engine.yml` and the session it sets itself in
`policy/params.yml` (`policymaker_session`: model alias, effort, turns and time; the job's limit is the hard bound)."""
import common as c
import managed_resources as resources


def positive(value):
    return type(value) is int and value > 0


def profile():
    base = dict(c.cfg()["policymaker"], agent=True)
    resources.role_profiles()
    base["layer"] = resources.ROOT
    tune, default = c.params()["policymaker_session"], c.PARAMS["policymaker_session"]
    tune = tune if isinstance(tune, dict) else default
    # Only these four: permissions stay the owner's. A value the engine cannot use falls back to its default.
    for key, usable in (("model", lambda v: isinstance(v, str) and v), ("effort", lambda v: isinstance(v, str) and v),
                        ("max_turns", positive), ("timeout_minutes", positive)):
        base[key] = tune.get(key) if usable(tune.get(key)) else default[key]
    return base


def profile_of(role):
    if role == "policymaker":
        return profile()
    return c.profiles().get(role)

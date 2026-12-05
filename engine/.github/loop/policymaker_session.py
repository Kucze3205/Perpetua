"""Policymaker-owned session tuning constrained by owner configuration."""
import common as c
import managed_resources as resources


def profile():
    cfg = c.cfg()
    base = dict(cfg["policymaker"], agent=True)
    resources.role_profiles()
    base["layer"] = resources.ROOT
    # Explicit owner ceilings take precedence over the configured session defaults.
    ceilings = cfg.get("policymaker_session_ceilings") or {
        "models": [base["model"]], "efforts": ["low", "medium", base["effort"]],
        "max_turns": base["max_turns"], "timeout_minutes": base["timeout_minutes"],
    }
    tune = c.params().get("policymaker_session") or {}
    if not isinstance(tune, dict) or set(tune) - {"model", "effort", "max_turns", "timeout_minutes"}:
        raise ValueError("policymaker_session supports only model, effort, max_turns and timeout_minutes")
    tune = {key: value for key, value in tune.items() if value is not None}       # null: the engine's own setting
    for key, allowed in (("model", "models"), ("effort", "efforts")):
        value = tune.get(key, base[key])
        if value not in ceilings[allowed]:
            raise ValueError("policymaker_session %s exceeds the owner's allowed %s" % (key, allowed))
        base[key] = value
    for key in ("max_turns", "timeout_minutes"):
        value, ceiling = tune.get(key, base[key]), ceilings[key]
        if type(value) is not int or type(ceiling) is not int or min(value, ceiling) <= 0:
            raise ValueError("policymaker_session %s and its owner ceiling must be positive integers" % key)
        base[key] = min(value, ceiling)
    return base


def profile_of(role):
    if role == "policymaker":
        return profile()
    return c.profiles().get(role)

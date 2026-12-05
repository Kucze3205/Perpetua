"""A model alias: a name under `models:` in `policy/params.yml` for one session provider + model pair, e.g.
`fable: {provider: claude, model: claude-fable-5-2}` (CONTEXT.md). Every role names its alias in one place: an
execution role in its profile, the Policymaker in `policymaker_session.model`; a task's `model:<alias>` label goes before
the profile. Changing a role's model is one edit: of the alias, or of the one place that names it.
"""
import common as c
import session_provider


def resolve(alias):
    """The pair `alias` names: {"alias", "provider", "model"}. ValueError, naming the alias, when the policy has no such
    alias, its entry is not a provider + model pair, or the loop has no such provider."""
    entry = c.params()["models"].get(alias)
    if not isinstance(entry, dict) or not isinstance(entry.get("model"), str) or not entry["model"]:
        raise ValueError("model alias `%s` is not a provider + model pair under `models` in policy/params.yml" % alias)
    if entry.get("provider") not in session_provider.PROVIDERS:
        raise ValueError("model alias `%s` names provider `%s`, which this loop does not have" % (alias, entry.get("provider")))
    return {"alias": alias, "provider": entry["provider"], "model": entry["model"]}

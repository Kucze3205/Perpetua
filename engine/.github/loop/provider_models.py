"""The models a session provider has now: an optional part of a provider (`session_provider`), `SCRIPT models`, one model
per line, exit 0; a provider without it, or whose listing fails, has no list.

Only the provider's credential can ask, and it is never in a job with the GitHub token. So the list is asked where the
credential already is: in the session job's credential check, before any code of the loop or the agent runs there. The
agent's start holds its model to that list (`agent.sh`), and the list leaves the job as its outputs (data): "Take in
results" keeps it in `PATH` on the default branch (`record`). Each session of a provider asks again, so nobody refreshes the
list; the default branch changes only when the answer does, and `changed_at` is the check that first saw the answer kept now. The policy check reads the kept lists (`refusal`: an alias on a model outside its
provider's list is refused at the merge and in the Policymaker's session) and the Policymaker sees them in
`.session/loop-state.json` (`lists`).
"""
import json
import re

import common as c
import session_provider

PATH = ".github/loop/data/provider-models.json"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,127}")
MOST = 500              # names a list may have; a longer answer is no list


def parse(text):
    """The list in a provider's answer (the session job's output, names separated by white space); None when it gave none
    or what it gave is not a list of model names."""
    names = (text or "").split()
    if not names or len(names) > MOST or not all(NAME.fullmatch(x) for x in names):
        return None
    return list(dict.fromkeys(names))


def kept():
    """What the default branch keeps: {provider: {"models", "changed_at"}}, empty when nothing is kept or it cannot be read."""
    text = c.safe_read(".", PATH)
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def lists():
    """{provider: {"models": [names] or None (it has no list now), "changed_at": the check that first saw this
    answer, later checks gave the same, None: never asked}} for every provider of the loop: what the Policymaker is shown."""
    data = kept()
    out = {}
    for name in session_provider.PROVIDERS:
        entry = data.get(name) if isinstance(data.get(name), dict) else {}
        out[name] = {"models": entry.get("models") if isinstance(entry.get("models"), list) else None,
                     "changed_at": entry.get("changed_at") if isinstance(entry.get("changed_at"), str) else None}
    return out


def record(n, provider, models, checked_at):
    """Keep what session n's credential check got from `provider` (`MODELS`, `MODELS_AT` of the session job): a list, or no
    list when the provider gave none, with the time of that check (`changed_at`). Only a changed answer is committed: the same
    list again, or still none, leaves the default branch as it is. Nothing when the check did not run (a script session, a
    credential that is not alive)."""
    if provider not in session_provider.PROVIDERS or not checked_at or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", checked_at):
        return
    for attempt in range(5):
        baseline = c.file_digest(PATH)
        data = kept()
        if lists()[provider]["models"] == parse(models):
            return
        data[provider] = {"models": parse(models), "changed_at": checked_at}
        try:
            c.commit_main({PATH: json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"},
                          "epilogue #%s: the models of %s" % (n, provider), expected={PATH: baseline})
            return
        except c.ConcurrentChange:
            if attempt == 4:
                raise
            c.sync_main()


def refusal(alias, entry):
    """Why the provider + model pair `entry` of `alias` is refused by its provider's kept list (None: it has no list, or
    the model is on it)."""
    kept_list = lists().get(entry["provider"]) or {}
    if kept_list.get("models") is None or entry["model"] in kept_list["models"]:
        return None
    return ("model alias `%s` names model `%s`, which provider `%s` does not have now (its list, unchanged since %s: %s)"
            % (alias, entry["model"], entry["provider"], kept_list["changed_at"], ", ".join(kept_list["models"])))

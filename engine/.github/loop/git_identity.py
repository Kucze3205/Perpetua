"""Who a commit of the loop is by. When `engine.yml` names an author (name and e-mail), that person is the author and
the committer of every commit the loop makes: the admission of a session's output and the engine's own commits.
Without one, admission is by the `executor` and the engine commits as the Actions bot. Set on every git call that
writes history: nothing depends on a global git config of the machine."""
BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")
WRITES_HISTORY = {"commit", "rebase", "merge", "cherry-pick", "revert"}


def person(author):
    """`(name, email)` of the named author; None for `null`, `""`, `{}` or a name without an e-mail (or the reverse)."""
    a = author() or {}
    return (a["name"], a["email"]) if a.get("name") and a.get("email") else None


def _by(who):
    return {"GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1], "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1]}


def env(args, author):
    """The environment for `git <args>`; `author()` returns `engine.yml`'s author and is read only for a call that
    writes history."""
    sub = next((a for i, a in enumerate(args) if a[:1] != "-" and (i == 0 or args[i - 1] != "-c")), "")
    return _by(person(author) or BOT) if sub in WRITES_HISTORY else {}


def admission(author):
    """The identity of the commit that admits a session's output: the named author, else none (the `executor`'s)."""
    who = person(author)
    return _by(who) if who else {}

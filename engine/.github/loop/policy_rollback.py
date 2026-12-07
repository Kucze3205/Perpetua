"""Where a rollback of `policy/` (`iteration.revert_policy`) may go, and whether it may go there.

The target is the state in which the last iteration closed, never older than the last engine update: the update's own state
(after its repairs) when the iteration closed before it. The update leaves its mark, the tag MARK (the update procedure,
`skills/perpetua-setup`); a loop updated before the mark existed has none, and `setup-baseline` stays its boundary. The
check cannot see a field whose meaning changed, so the boundary holds whatever the check says.

The target must pass the policy check on its own tree. One that does not is not rolled back to: the iterations hold for the
owner (`policy_hold`) under a ref that carries the policy revision they held at, so the hold lasts while `policy/` stays
the one that failed, and a changed `policy/` that passes the check releases it at the next start (`held`).
"""
import shutil
import tempfile

import common as c
import iteration as it
import managed_resources as resources
import owner_requests as requests
import policy_check
import policy_hold

MARK = "engine-update"          # the commit of the last engine update on the default branch
REF = "rollback-target-"        # + the policy revision on main when the rollback was refused


def commit(name):
    return c.git(".", "rev-list", "-n", "1", name, check=False).stdout.strip() or None


def target(last):
    """The state to return to: `last` (the commit in which the last iteration closed, None: none closed) unless it is older
    than the boundary (MARK, else `setup-baseline`), which is then the target. None: nothing to return to."""
    boundary = commit(MARK) or commit("setup-baseline")
    if last and (not boundary or c.git(".", "merge-base", "--is-ancestor", boundary, last, check=False).returncode == 0):
        return last
    return boundary


def passes(target, why):
    """Whether the definitions at `target` pass the policy check; when not, the iterations hold with the reasons. A check that
    could not run (`check_results.TokenlessUnavailable`) raises: nothing is rolled back and the failure is tried again."""
    tree = tempfile.mkdtemp(prefix="rollback-target-")
    try:
        c.git(".", "worktree", "add", "-q", "--detach", tree, target)
        try:
            reasons = policy_check.reasons(tree)
        except (ValueError, it.PolicyScriptError) as e:
            reasons = ["the policy cannot be read: %s" % e]
    finally:
        c.git(".", "worktree", "remove", "--force", tree, check=False)
        shutil.rmtree(tree, ignore_errors=True)
    if reasons:
        policy_hold.hold(REF + resources.revision(), "policy/ cannot be rolled back", reasons + [
            "The engine would have returned `execution/` and `policy/` to %s, which fails the check above, because: %s." % (target[:8], why)],
            "Fix `policy/` on the default branch so that it works (the iteration failed on it). Closing this request instead "
            "lets the iterations start on `policy/` as it is.")
    return not reasons


def held():
    """Whether a refused rollback holds the iterations: its request is open and `policy/` is still the one it was refused on.
    The caller has seen the current policy pass the check, so a rollback hold on any other policy is released."""
    current, hold = REF + resources.revision(), False
    for x in requests.open_requests():
        ref = c.marker(x["body"] or "", "request-ref") or ""
        if ref == current:
            hold = True
        elif ref.startswith(REF):
            c.close_issue(x["number"], "completed")
    return hold

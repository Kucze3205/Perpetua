"""Where a rollback of `policy/` (`iteration.revert_policy`) may go, and whether it may go there.

The target is the state in which the last iteration closed, never older than the last engine update: the update's own state
(after its repairs) when the iteration closed before it. The update leaves its mark, the tag MARK (the update procedure,
`skills/perpetua-setup`); a loop updated before the mark existed has none, and `setup-baseline` stays its boundary. The
check cannot see a field whose meaning changed, so the boundary holds whatever the check says.

The target must pass the policy check on its own tree. One that does not is not rolled back to: the iterations hold for the
owner (`policy_hold`) under a ref that carries the policy revision they held at, so the hold lasts while `policy/` stays
the one that failed (`held`).
"""
import common as c
import iteration as it
import managed_resources as resources
import merge
import owner_requests as requests
import policy_check
import policy_hold

MARK = "engine-update"          # the commit of the last engine update on the default branch
REF = "rollback-refused-"       # + the policy revision on the default branch when the rollback was refused


def resolve(ref):
    return c.git(".", "rev-list", "-n", "1", ref, check=False).stdout.strip() or None


def target(last_closed):
    """The state to return to: `last_closed` (the commit in which the last iteration closed; None: none closed) unless it is
    older than the boundary (MARK, else `setup-baseline`), which is then the target. None: nothing to return to."""
    boundary = resolve(MARK) or resolve("setup-baseline")
    if last_closed and (not boundary or c.git(".", "merge-base", "--is-ancestor", boundary, last_closed, check=False).returncode == 0):
        return last_closed
    return boundary


def refused(target, why):
    """Whether the definitions at `target` fail the policy check; when they do, the iterations hold with the reasons. The rules
    that run policy scripts (`policy_check.NEEDS_GITHUB`) are left out: each would be a Tokenless run inside the job that
    rolls back, and the next start runs the whole check on what the rollback leaves (`policy_hold.start_ok`)."""
    with merge.Tree(target) as tree:
        try:
            reasons = policy_check.reasons(tree, skip=policy_check.NEEDS_GITHUB)
        except (ValueError, it.PolicyScriptError) as e:
            reasons = ["the policy cannot be read: %s" % e]
    if reasons:
        policy_hold.hold(REF + resources.revision(), "policy/ cannot be rolled back", reasons + [
            "The engine would have returned `execution/` and `policy/` to %s, which fails the check above, because: %s." % (target[:8], why)],
            "Fix `policy/` on the default branch so that it works (the iteration failed on it). Closing this request instead "
            "lets the iterations start on `policy/` as it is.")
    return bool(reasons)


def held():
    """Whether a refused rollback holds the iterations: its request is open and `policy/` is still the one it was refused on.
    A refused rollback's request on any other `policy/` is released: the start checks the changed policy on its own."""
    current, hold = REF + resources.revision(), False
    for x in requests.open_requests():
        ref = c.marker(x["body"] or "", "request-ref") or ""
        if ref == current:
            hold = True
        elif ref.startswith(REF):
            policy_hold.release(ref)
    return hold

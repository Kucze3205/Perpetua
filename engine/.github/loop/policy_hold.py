"""A hold: something is wrong with the policy, so iterations do not start and the owner is asked once.

`hold` opens one owner request per `ref` (the same ref asked again: the same request); `release` closes it. The start of an
iteration uses them with the policy check (`start_ok`); a rollback of `policy/` can use them for its own refs. A hold is
not a verdict on GitHub: a check that could not run holds nothing.
"""
import check_results
import common as c
import iteration as it
import owner_requests as requests
import policy_check
import policy_rollback

REF = "policy-check"
KIND = "question"


def hold(ref, title, reasons, todo):
    """The one open request for `ref`, opened with `reasons` (what is wrong) and `todo` (what to do) when there is none."""
    n = requests.request_open(KIND, ref=ref)
    if n:
        return n
    return requests.open_request(KIND, title, "\n".join("- %s" % x for x in reasons), "Iterations do not start while this holds.",
                                 "%s This request closes by itself once it is fixed, and the loop goes on at its next start." % todo, ref=ref)


def release(ref):
    """Close the request `ref` holds, if any."""
    n = requests.request_open(KIND, ref=ref)
    if n:
        c.close_issue(n, "completed")


def plan():
    """The check `start_ok` runs, for `iteration_start.prepare` to record under `check_results.planning`: its policy scripts
    then run in "Decide whether the Policymaker runs" with the trigger, not each in a Tokenless run of its own at the start."""
    policy_check.reasons(".")


def start_ok():
    """Whether an iteration may start: the policy on the default branch passes the check. A failing check holds the iterations
    with the reasons; a passing one releases the hold. A check that could not run (GitHub, the tokenless job) neither holds
    nor releases: the start waits as for any other outage of GitHub. A refused rollback of `policy/` holds too
    (`policy_rollback.held`). The owner's manual edit is checked here, not at the push (an open working assumption, see docs)."""
    try:
        reasons = policy_check.reasons(".")
    except check_results.TokenlessUnavailable as e:
        c.say("the policy check did not run, no iteration started: %s" % e)
        return False
    except (ValueError, it.PolicyScriptError) as e:
        reasons = ["the policy cannot be read: %s" % e]
    if not reasons:
        release(REF)
        if policy_rollback.held():
            c.say("a rollback of policy/ was refused and policy/ has not changed since: no iteration started")
            return False
        return True
    if policy_rollback.held():          # its request already asks the owner to fix this policy
        return False
    hold(REF, "The policy does not work with this engine", reasons,
         "Fix `policy/` on the default branch as each reason says (for example remove the field it names from `policy/params.yml`).")
    return False

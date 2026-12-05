"""The owner's gate narrowed to the paths the policy reserves for the owner (`owner_gate.reserved_paths` in
`policy/params.yml`). With a non-empty list, work that touches none of them enters after `check` alone: accepted and
counted as progress, marked ROUTINE so a reader of the record tells it from a judged change. An empty list (or none)
keeps every change waiting for the owner. Only `gate.kind: owner` waits for the owner, so `script` is untouched.
"""
import common as c
import managed_resources as resources

# The one text of the routine merge: the verdict's `detail`; the iteration record's annotation is to reuse it, not copy it.
ROUTINE = "routine change outside the owner's reserved paths, not evaluated"


def reserved_paths():
    """The policy's list in force (the accepted `policy/params.yml`); anything but a list of strings is no list."""
    section = c.params().get("owner_gate")
    paths = section.get("reserved_paths") if isinstance(section, dict) else None
    return [p for p in paths if isinstance(p, str) and p] if isinstance(paths, list) else []


def verdict(gate_verdict, cand, baseline):
    """The gate's verdict, or the routine acceptance when the owner would decide but the work in `cand` since `baseline`
    touches no reserved path. A move or a deletion touches its old path; paths in `direct_paths` are not work."""
    reserved = reserved_paths() if gate_verdict.get("verdict") == "pending-owner" else []
    if not reserved:
        return gate_verdict
    touched = c.git(cand, "diff", "--name-only", "--no-renames", "-z", baseline, "HEAD").stdout.split("\0")[:-1]
    if any(c.path_match(f, reserved) for f in touched if not resources.is_direct(f)):
        return gate_verdict
    return {"verdict": "accepted", "improved": True, "detail": ROUTINE}

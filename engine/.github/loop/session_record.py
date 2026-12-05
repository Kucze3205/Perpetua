"""The iteration record's view of one session and of the iteration's tokens: built from the facts in the session's report."""
import json

import common as c
import owner_gate
import session_reports
import session_startup


def tag(n):
    return "%04d" % n


def session_summary(x, streams=()):
    f = c.report_fields(x["number"])
    names = c.label_names(x)

    def num(k):
        return int(float(f[k])) if f.get(k, "").replace(".", "", 1).isdigit() else 0
    return {"issue": x["number"], "role": (c.roles_of(names) or [""])[0], "model": f.get("model"), "effort": f.get("effort"),
            "startup": session_startup.summary(x["number"]),
            **session_reports.references(x["number"]),
            "status": f.get("status"), "verification": f.get("verification"), "check": f.get("check"), "verdict": f.get("verdict"),
            "improved": f.get("improved") == "true", "annotation": owner_gate.ROUTINE if f.get("detail") == owner_gate.ROUTINE else None,
            "merged": f.get("merged") == "true", "branch": f.get("branch"), "commit": f.get("commit"),
            "tokens": {"in": num("tokens_in"), "out": num("tokens_out"), "cache_read": num("cache_read"), "cache_write": num("cache_write")},
            "models": json.loads(f["models"]) if f.get("models", "").startswith("{") else {},
            "turns": num("turns"), "cache_read_per_turn": cache_read_per_turn(num("cache_read"), num("turns")), "peak_context": num("peak_context"), "attempts": num("attempts"), "agent_s": num("agent_s"), "gate_s": num("gate_s"), "total_s": num("total_s"),
            "parked_s": num("parked_s"), "runner": f.get("runner"), "artifacts": num("artifacts"),
            # Named only when the artifact exists: a failed upload (quota) leaves no field, not a dangling name.
            **({"stream": s} if (s := "stream-%s-%s" % (tag(c.iteration_of(names) or 0), x["number"])) in streams else {})}


def index_line(r):
    """One iteration of the index the Policymaker reads: the record's headline, and the annotation of a routine merge."""
    o = r.get("outcome", {})
    return {"n": r["iteration"], "status": r["status"],
            "verdict": (o.get("verdict") or {}).get("value"), "improved": (o.get("verdict") or {}).get("improved", False),
            "annotation": next((s["annotation"] for s in o.get("sessions", []) if s.get("annotation")), None),
            "tasks": len(r.get("tasks", [])), "wall_s": o.get("wall_s"), "tokens": o.get("tokens"),
            "orders_refused": (r.get("policy") or {}).get("orders_refused")}


def cache_read_share(tokens):
    """Which part of the context tokens came from the prompt cache; None when there were none."""
    total = tokens["in"] + tokens["cache_read"] + tokens["cache_write"]
    return round(tokens["cache_read"] / total, 3) if total else None


def cache_read_per_turn(cache_read, turns):
    """The mean cache read of a turn, a whole number; None when there were no turns (a script, a crash before the first)."""
    return cache_read // turns if turns else None


def token_totals(sessions):
    """The tokens of the iteration: the sum over all its sessions, and by model."""
    sums = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
    by_model = {}
    for s in sessions:
        for k in sums:
            sums[k] += s["tokens"][k]
        for m, t in s["models"].items():
            b = by_model.setdefault(m, {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0})
            for k in b:
                b[k] += t.get(k, 0)
    return dict(sums, by_model=by_model, cache_read_share=cache_read_share(sums),
                cache_read_per_turn=cache_read_per_turn(sums["cache_read"], sum(s["turns"] for s in sessions)))

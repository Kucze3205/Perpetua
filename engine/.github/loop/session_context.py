"""Recipient history: the kernel gathers facts, `policy/session-state.py` shapes what the session receives.

Selection (what the role may see) precedes shaping. The views are disposable, backed by existing records.
"""
import glob
import json
import os
import re

import common as c
import policy_script
import session_reports

STATE_BYTES = 8 * 1024 * 1024       # what the engine accepts from policy/session-state.py
MAX_FILES = 20000
SAFE = re.compile(r"history/[\w.@=+-]+(/[\w.@=+-]+)*")


def write(directory, path, value):
    target = os.path.join(directory, path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1) + "\n")


def facts(directory, role, state, full):
    """The records and report snapshots, and the stored state, a session is staged with."""
    import iteration as it

    records, reports = [], []
    for path in it.record_files() if full else sorted(glob.glob(os.path.join(directory, "exports/records/*.json"))):
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
        records.append(record)
    if full:
        reports += [record["report"] for _, record in session_reports.source_records()]
    for pattern in ("reports/*.json", "exports/reports/*.json"):
        for path in sorted(glob.glob(os.path.join(directory, pattern))):
            with open(path, encoding="utf-8") as fh:
                report = json.load(fh)
            if isinstance(report, dict) and "body" in report:
                reports.append(report)
    outboxes = session_reports.outboxes()
    return {"role": role, "state": state, "outboxes": outboxes, "full": full, "checkout": c.head(), "records": records, "reports": reports}


def settle(bundle, state_facts, directory):
    """In the job that holds no token: run `policy/session-state.py` on the engine's `facts` and write `.session/history/` and,
    with a `loop_state`, `.session/loop-state.json` into `directory`, as it shapes them. Returns the paths it wrote (relative to
    `directory`). No script: nothing is written. Raises PolicyScriptError for an answer the engine refuses."""
    out = policy_script.run(bundle, "session-state.py", state_facts, max_bytes=STATE_BYTES)
    if out is None:
        return []
    files, loop_state = accepted(out)
    for path, text in files.items():
        write(directory, path, text)
    if loop_state is not None:
        write(directory, "loop-state.json", loop_state)
    return list(files) + (["loop-state.json"] if loop_state is not None else [])


def accepted(out):
    """(files, loop_state) of what `policy/session-state.py` printed (`out`); anything else raises PolicyScriptError. The
    policy check (`policy_check`) applies the same rule."""
    files, loop_state = out.get("files"), out.get("loop_state")
    if (not isinstance(files, dict) or len(files) > MAX_FILES or not (loop_state is None or isinstance(loop_state, dict))
            or any(not isinstance(k, str) or not isinstance(v, str) or not SAFE.fullmatch(k) or ".." in k.split("/")
                   for k, v in files.items())):
        raise policy_script.PolicyScriptError("policy/session-state.py: `files` must map history/ paths to text and `loop_state` be an object or null")
    return files, loop_state

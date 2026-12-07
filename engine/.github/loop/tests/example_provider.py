"""A session provider the owner adds (#460), for the tests: the Python half of the "Example CLI", whose CLI is the scripted
`example_provider.sh`. It is written the way `session_provider` asks an owner to write one; nothing in the engine knows it.
"""
import json
import os

NAME = "example"
TOOL = "Example CLI"
CREDENTIAL = "EXAMPLE_TOKEN"
SECRETS = (CREDENTIAL,)
SCRIPT = "example_provider.sh"
FILES = ("stream_filter.py",)          # it shows its timeline with the engine's filter: it speaks Claude's stream shape
RESULT = "provider-result.json"
DEFAULT_MODEL = "example-model-2"


def tool_version():
    return "1.0.0"


def dead_credential(code):
    return ("dead Example credential (HTTP %s)" % code, "The Example CLI refused `%s` (HTTP %s). No Example session can start." % (CREDENTIAL, code),
            "Store a live Example token as the repo secret `%s`. Then close this issue." % CREDENTIAL)


def result(tmp, exit_code):
    try:
        with open(os.path.join(tmp, RESULT), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = None
    d = d if isinstance(d, dict) else {}
    cause = " ".join(p for p in ("error=%s" % d["error"] if d.get("error") else "",
                                  "exit=%s" % exit_code if exit_code not in ("0", "") else "") if p)
    if not d:
        cause = "no-result exit=%s" % exit_code
    tokens = d.get("tokens") or {}
    return {"cause": cause, "limited": bool(d.get("limited")), "reset": None,
            "usage": {"turns": d.get("turns"), "peak_context": None, "tokens_in": tokens.get("in", 0), "tokens_out": tokens.get("out", 0),
                      "cache_read": None, "cache_write": None, "models": None},
            "limits": None}

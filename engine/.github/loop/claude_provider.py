"""The Claude session provider, the only one in the box (`session_provider` names the interface, ADR-0008): Claude Code
(`claude -p`) on a subscription token. Its shell half, `claude_provider.sh`, installs the CLI and runs the session; this half
checks the credential, reads what the CLI left and checks a limit the session claims. Pure reading and HTTP, no GitHub.
Standard library only: the shell half runs it alone on the session's machines (`credential`, `limit`), without the engine.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

NAME = "claude"
TOOL = "Claude Code"
CREDENTIAL = "CLAUDE_CODE_OAUTH_TOKEN"
SECRETS = (CREDENTIAL, "ANTHROPIC_API_KEY")          # never reach a subprocess of the engine
SCRIPT = "claude_provider.sh"
FILES = ("stream_filter.py", "claude_provider.py")     # what `SCRIPT` needs beside it on the session's machines
RESULT = "claude-execution-output.json"                # the `result` event, written by stream_filter.py
STREAM = "stream.ndjson"                               # the raw stream of the session, written by stream_filter.py
DEFAULT_MODEL = "claude-sonnet-5-5"                    # what a session falls back to when its own model is unavailable; changes with the engine
WINDOWS = ("five_hour", "seven_day")                   # the limit windows a snapshot reads
API = "https://api.anthropic.com/v1/"
HEADERS = {"anthropic-version": "2023-06-01", "anthropic-beta": "oauth-2025-04-20"}


def tool_version():
    import common
    return str(common.cfg()["cli_version"])


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def dead_credential(code):
    """The outage a dead or revoked credential opens: (title, what stopped, what the owner does)."""
    return ("dead Claude credential (HTTP %s)" % code, "The probe of `%s` returned %s. No session can start." % (CREDENTIAL, code),
            "Generate a new token (`claude setup-token`) and store it as the repo secret. Then close this issue.")


def request(path, data=None):
    headers = dict(HEADERS, Authorization="Bearer " + os.environ.get(CREDENTIAL, ""))
    if data is not None:
        headers["content-type"] = "application/json"
    return urllib.request.Request(API + path, headers=headers, method="POST" if data is not None else "GET",
                                  data=json.dumps(data).encode() if data is not None else None)


def probe():
    """Credential probe: `GET /v1/models`, HTTP 200 alive, 401 dead, 403 revoked. Whether this call draws on the usage limit
    is not measured (#440 saw no limit headers): nothing here assumes it does not."""
    try:
        return urllib.request.urlopen(request("models"), timeout=20).status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0    # a transient network failure is not a dead credential


def models():
    """The model ids the provider has now: the `data` ids of `GET /v1/models` (#440: 200 on the subscription token). Whether
    that list is the subscription's own or the whole catalog is not known. None when there is no credential, the call fails,
    or the answer is not one complete page: a partial list would refuse models the provider has."""
    if not os.environ.get(CREDENTIAL):
        return None
    try:
        with urllib.request.urlopen(request("models"), timeout=20) as reply:
            page = json.loads(reply.read().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    rows = page.get("data") if isinstance(page, dict) else None
    if not isinstance(rows, list) or page.get("has_more") or not rows:
        return None
    ids = [row.get("id") for row in rows if isinstance(row, dict)]
    return ids if len(ids) == len(rows) and all(isinstance(i, str) for i in ids) else None


def model_unavailable(model):
    """Whether the provider does not know `model` (retired or unknown): HTTP 404 on one token of output. A limit (429), a
    dead credential, no credential or a network failure says nothing about the model: False."""
    if not os.environ.get(CREDENTIAL):
        return False
    try:
        urllib.request.urlopen(request("messages", {"model": model, "max_tokens": 1,
                                                    "messages": [{"role": "user", "content": "ok"}]}), timeout=30)
    except urllib.error.HTTPError as e:
        return e.code == 404
    except OSError:
        pass
    return False


def probe_limit():
    """The engine's own check of a usage limit a session claims: one token of output on the cheapest model. Returns
    (limited, reset): `limited` only on HTTP 429, `reset` from the provider's headers (a datetime, or None). A session's
    status files are data; they never park the loop alone."""
    try:
        urllib.request.urlopen(request("messages", {"model": "claude-haiku-5-5", "max_tokens": 1,
                                                    "messages": [{"role": "user", "content": "ok"}]}), timeout=30)
        return False, None
    except urllib.error.HTTPError as e:
        if e.code != 429:
            return False, None
        reset = e.headers.get("anthropic-ratelimit-unified-reset") or ""
        if reset.isdigit():
            return True, datetime.fromtimestamp(int(reset), timezone.utc)
        after = e.headers.get("retry-after") or ""
        return True, now() + timedelta(seconds=int(after)) if after.isdigit() else None
    except OSError:
        return False, None


def result(tmp, exit_code):
    """What the session left in `tmp`, in the common shape (`session_provider.result`)."""
    path = os.path.join(tmp, RESULT)
    cause, limited, reset = machine_cause(path, exit_code)
    return {"cause": cause, "limited": limited, "reset": reset, "usage": usage_fields(path),
            "limits": limit_snapshot(os.path.join(tmp, STREAM))}


def limit_snapshot(stream_path):
    """How much of each limit window the pass had used, from the last `rate_limit_event` of its stream that reports windows
    (`rate_limit_info.unifiedWindows`; a rejection reports none, so it never hides the reading before it):
    {window: {"used_pct", "resets_at"} or None}. None when no event reported windows: no measurement, never a zero."""
    last = None
    try:
        with open(stream_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"unifiedWindows"' not in line:
                    continue
                try:
                    w = json.loads(line)["rate_limit_info"]["unifiedWindows"]
                    snap = {k: window(w.get(k)) for k in WINDOWS}
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                last = snap if any(snap.values()) else last
    except OSError:
        pass
    return last


def window(w):
    """One window: `utilization` 0.16 -> 16 percent, and its reset; None when the event does not report it."""
    if not isinstance(w, dict) or not isinstance(w.get("utilization"), (int, float)) or not isinstance(w.get("resetsAt"), int):
        return None
    return {"used_pct": round(w["utilization"] * 100), "resets_at": iso(datetime.fromtimestamp(w["resetsAt"], timezone.utc))}


def machine_result(path):
    """(raw text, the `result` event of a Claude session as a dict: {} when it does not parse); None without the file."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    try:
        d = json.loads(raw)
        d = d[-1] if isinstance(d, list) and d else d
    except ValueError:
        d = {}
    return raw, d if isinstance(d, dict) else {}


def machine_cause(exec_path, exit_code):
    """Cause verbatim from the execution file, no interpretation. Never by `subtype`."""
    got = machine_result(exec_path)
    if got is None:
        return "no-execution-file exit=%s" % exit_code, False, None
    raw, d = got
    parts = []
    if d.get("api_error_status"):
        parts.append("api_error_status=%s" % d["api_error_status"])
    if d.get("terminal_reason"):
        parts.append("terminal_reason=%s" % d["terminal_reason"])
    if d.get("is_error") and not parts:
        parts.append("is_error=true")
    if exit_code not in ("0", "", None):
        parts.append("exit=%s" % exit_code)
    limited = bool(re.search(r"hit your .{0,40}limit|rate_limit", raw, re.I))
    m = re.search(r'"resets?_?[aA]t"\s*:\s*(\d{10,13})', raw)
    reset = None
    if m:
        ts = int(m.group(1))
        reset = datetime.fromtimestamp(ts / 1000 if ts > 10**11 else ts, timezone.utc)
    return " ".join(parts), limited, reset or text_reset(raw)


def usage_fields(exec_path):
    """Tokens and turns of a session from its `result` event: per model when `modelUsage` is there, else `usage`."""
    got = machine_result(exec_path)
    d = got[1] if got else {}
    u, mu = d.get("usage") or {}, d.get("modelUsage") or {}
    per = {m: {"in": v.get("inputTokens", 0), "out": v.get("outputTokens", 0), "cache_read": v.get("cacheReadInputTokens", 0),
               "cache_write": v.get("cacheCreationInputTokens", 0)} for m, v in mu.items()}
    if per:
        tot = {k: sum(v[k] for v in per.values()) for k in ("in", "out", "cache_read", "cache_write")}
    else:
        tot = {"in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0), "cache_read": u.get("cache_read_input_tokens", 0),
               "cache_write": u.get("cache_creation_input_tokens", 0)}
    return {"turns": d.get("num_turns"), "peak_context": d.get("peak_context") or None, "tokens_in": tot["in"], "tokens_out": tot["out"], "cache_read": tot["cache_read"],
            "cache_write": tot["cache_write"], "models": json.dumps(per, separators=(",", ":"), sort_keys=True) if per else None}


RESET_TEXT = re.compile(r"resets\s+(?:([A-Z][a-z]{2})\s+(\d{1,2}),?\s+(?:at\s+)?)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)\s*(?:\(([^)]+)\))?", re.I)


def text_reset(raw, ref=None):
    """'resets 7:20am (UTC)' / 'resets Oct 2, 5am (Europe/Warsaw)': the CLI's wording when there is no `resetsAt`."""
    m = RESET_TEXT.search(raw)
    if not m:
        return None
    mon, day, h, mi, ap, tz = m.groups()
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(tz) if tz else timezone.utc
    except Exception:
        zone = timezone.utc
    ref = (ref or now()).astimezone(zone)
    h = int(h) % 12 + (12 if ap.lower() == "pm" else 0)
    t = ref.replace(hour=h, minute=int(mi or 0), second=0, microsecond=0)
    if mon:
        t = t.replace(month=datetime.strptime(mon[:3].title(), "%b").month, day=int(day))
        if t < ref - timedelta(days=1):
            t = t.replace(year=t.year + 1)
    elif t <= ref:
        t += timedelta(days=1)
    return t.astimezone(timezone.utc)


def main(argv):
    """`credential`: the probe's HTTP status. `limit`: the engine's own check of a usage limit, `true RESET`, `true` (no reset
    said) or `false`; `model NAME`: `unavailable` when the provider does not know the model, else `available`; `models`: the
    ids it has now, one per line, or exit 1 with nothing printed. What the session job and "Check the usage limit" print to
    their outputs."""
    if argv[1:] == ["credential"]:
        print(probe())
    elif argv[1:] == ["limit"]:
        limited, reset = probe_limit()
        print(("true " + iso(reset) if reset else "true") if limited else "false")
    elif argv[1:2] == ["model"] and len(argv) == 3:
        print("unavailable" if model_unavailable(argv[2]) else "available")
    elif argv[1:] == ["models"]:
        ids = models()
        if ids is None:
            return 1                       # no list: nothing printed
        print("\n".join(ids))
    else:
        sys.stderr.write("usage: claude_provider.py credential | limit | model NAME | models" + chr(10))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

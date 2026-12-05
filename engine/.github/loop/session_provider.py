"""The session provider: the one place the engine meets an agent CLI (ADR-0008). A session starts on the native CLI of one
provider and runs on it to its end; the engine outside the provider does not know which CLI that was. Only the owner adds
a provider (engine zone: its code here, its credential as a repository secret); Claude is the only one in the box.

A provider is a module with:
- `NAME`, `TOOL` (the CLI the owner sees in the step names) and `tool_version()`;
- `SECRETS`: every name of its credential, kept from the engine's subprocesses (the workflows wire the secret itself:
  GitHub hands one over only by its literal name);
- `probe()`: its credential, as an HTTP status (200 alive, 401 dead, 403 revoked, 0 unknown), and `dead_credential(code)`:
  the outage a dead one opens;
- `SCRIPT` and `FILES`: its shell half and what that needs, staged on the session's machine. `SCRIPT install VERSION`
  installs the CLI, `SCRIPT version` prints it, `SCRIPT run` runs the whole session (model `$MODEL`, effort `$EFFORT`,
  `$MAX_TURNS`, `$AGENT_TIMEOUT` minutes, prompt `$TRUSTED/prompt.md`, engine contract `$TRUSTED/contract.md`) and exits
  with the CLI's code. While it runs it shows the Session timeline in the job log and writes it to `$RUNNER_TEMP/stream.ndjson`
  (the `stream` artifact and the Session summary are made from that file, in the event shape `session_summary` reads);
- `result(tmp, exit_code)`: what the session left in `tmp`, in the common shape: `cause` (verbatim, empty when none),
  `limited` and `reset` (the session says it hit the provider's usage limit, and when that resets: a datetime or None),
  `usage` (the report fields `turns`, `peak_context`, `tokens_in`, `tokens_out`, `cache_read`, `cache_write`, `models`),
  `limits` (how much of the provider's 5-hour and 7-day limit was used when the session ended: `five_hour` and `seven_day`,
  each {`used_pct`, `resets_at`} or None; None when the session measured none);
- `DEFAULT_MODEL` and `model_unavailable(model)`: the model a session falls back to (the Policymaker's, when its own is gone)
  and whether the provider does not know `model` any more; a usage limit is not that;
- `probe_limit()`: the engine's own check of a limit the session claims, (limited, reset). Only this parks the loop.
"""
import claude_provider

PROVIDERS = {claude_provider.NAME: claude_provider}
DEFAULT = claude_provider.NAME


def get(name=None):
    """The provider called `name`; none named (a script session, an older record): the default."""
    return PROVIDERS[name or DEFAULT]


def secrets():
    """Every name a provider's credential may have: kept out of the engine's subprocesses."""
    return tuple(s for p in PROVIDERS.values() for s in p.SECRETS)

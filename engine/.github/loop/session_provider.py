"""The session provider: the one place the engine meets an agent CLI (ADR-0008). A session starts on the native CLI of one
provider and runs on it to its end; the engine outside the provider does not know which CLI that was. Only the owner adds
a provider (engine zone: its two halves beside this file, a line in `PROVIDERS`, its credential as a repository secret
wired in session.yml); Claude is the only one in the box. A model alias names the provider (`model_alias`).

A provider is a Python module (the engine's half) and a shell script (its half on the session's machines):
- `NAME` (what a model alias names), `TOOL` (the CLI the owner sees in the step names) and `tool_version()`;
- `CREDENTIAL` and `SECRETS`: the repository secret its sessions get and every name its credential may have, kept from the
  engine's subprocesses. GitHub hands a secret over only by its literal name, so session.yml wires it, gated on the
  provider, on three steps of the provider's own sessions only and never in a job with the GitHub token:
  `NAME: ${{ needs.prep.outputs.provider == 'PROVIDER' && secrets.NAME || '' }}`;
- `dead_credential(code)`: the outage a dead credential opens, (title, what stopped, what the owner does);
- `SCRIPT` and `FILES`: its shell half and what that needs beside it, staged on the session's machines, where the engine's
  code is not. `SCRIPT install VERSION` installs the CLI, `SCRIPT version` prints it, `SCRIPT credential` prints the HTTP
  status of its credential (200 alive, 401 dead, 403 revoked, anything else unknown: the agent does not start on 401 or
  403), `SCRIPT limit` is the engine's own check of a usage limit, run on a fresh machine after an agent that ended with
  an error (`true RESET`, `true` or `false`; RESET as 2030-01-02T03:04:05Z: only this parks the session, and it sets the
  clock), `SCRIPT model NAME` prints `unavailable` when the provider does not know the model (retired, gone from the
  subscription: for Claude an HTTP 404; a usage limit is not that) and anything else when it does or cannot tell. It
  runs in the session job where the credential is, before the agent starts (`agent.sh`). Optionally `SCRIPT models`
  prints the models it has now, one per line, exit 0 (anything else: it has no list now); it runs in the credential
  check, and the engine holds the agent's start, the policy check and the Policymaker's view to it (`provider_models`). `SCRIPT run` runs the whole session (model `$MODEL`, effort `$EFFORT`, `$MAX_TURNS`, `$AGENT_TIMEOUT` minutes,
  prompt `$TRUSTED/prompt.md`, engine contract `$TRUSTED/contract.md`, in the task's checkout, where the agent writes
  `.session/report.md`) and exits with the CLI's code. While it runs it shows the Session timeline in the job log and writes
  it to `$RUNNER_TEMP/stream.ndjson` (the `stream` artifact and the Session summary are made from that file, in the event
  shape of `claude --output-format stream-json`: `stream_filter.py` does both from such a stream). What its `result` reads
  it leaves in `$RUNNER_TEMP/provider-result.json` (Claude's own files have their own names);
- `DEFAULT_MODEL`: the model a session falls back to when its own is unavailable (only the Policymaker's: it is the one
  who can fix the alias; any other role's task ends `blocked`, cause `start:model-unavailable`);
- `result(tmp, exit_code)`: what the session left in `tmp`, in the common shape: `cause` (verbatim, empty when none),
  `limited` and `reset` (the session says it hit the provider's usage limit, and when that resets: a datetime or None),
  `usage` (the report fields `turns`, `peak_context`, `tokens_in`, `tokens_out`, `cache_read`, `cache_write`, `models`),
  `limits` (how much of the provider's 5-hour and 7-day limit was used when the session ended: `five_hour` and `seven_day`,
  each {`used_pct`, `resets_at`} or None; None when the session measured none).
The default provider also gives `probe()`, the HTTP status of its credential, which the watchdog checks on every run.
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

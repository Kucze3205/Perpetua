# Session instructions and the machine boundary

The engine owns the common contract in `.github/loop/session-protocol.md`, the
report-reader and task-graph sections in `.github/loop/task-graph.md`,
and the Policymaker's ownership/order contract in `.github/loop/policymaker.md`.
`session_start.session_contract` selects sections by the engine-selected role and shaper label,
and adds verification/delivery instructions from shell access, and for execution roles the request not to read `policy/`.
Every role delivers file bytes, committed or not. A session is staged with a
baseline (`executor_boundary.record`); the epilogue builds one commit on it from the final files of the working tree
(`executor_boundary.import_candidate`, the same import as for execution sessions), without running the
agent's git. New untracked files outside the role's write paths (runner home files) are environment debris and are not admitted; symlinks, hard links and special files
refuse the admission. Write-path, protected-path, size and change checks apply unchanged.
All sessions retain trust, reporting and owner-request rules. Only the Policymaker
receives the policy-owned suggestion instructions; only it and the shaper receive graph and
report-reader instructions. There is no role-configurable contract selector.

Staging writes the selected contract once to a trusted file passed with
`--append-system-prompt-file`. There is no `.session/protocol.md` copy.
The selected layer's `protocol.md` work rules are placed in the starting user prompt;
editable rules never become system instructions. Work rules and starting templates
(`<layer>/prompts/role.md`, `policy/prompts/policymaker.md`) come from the accepted
tree. They cannot change parsed outputs, field ownership, required inputs, or
merge/security restrictions. Role skills remain
local to `<layer>/roles/` and staged with their complete references; global skill installations remain sources.

## Output admission

The engine records the staged baseline (`executor_boundary.record`) and never runs the
session's Git. The epilogue reads the regular files the working tree holds at the end,
committed or not, and builds one commit on the baseline (on a resume, see below) from those bytes
(`executor_boundary.import_candidate`). The commit has the real date of the admission; the
output is judged by its tree: a tree equal to the baseline's is no commit (nothing reaches
the default branch), and a tree an earlier admission on the same parent already holds keeps
that commit and its date (*Prepare the checks* and *Take in results* meet on one commit; a
resume that changed nothing leaves `task/N` where it was). A resume or fix round starts from
the session's own admission; its output replaces that commit on its parent, so one session is
one commit on the default branch however often it resumes. New untracked files outside the role's write
paths (runner home files) are environment debris and are not admitted.
Symlinks, hard links and special files refuse the admission. Binary contents, executable
modes and deletions are preserved. Worker Git configuration, hooks and attributes cannot
execute during the import. The result then passes the protected/write checks and the
merge path; the change gate still runs from the accepted tree with the reconstructed
candidate and accepted baseline.

Execution roles see the same checkout as policy roles. Policy internals are not hidden
from them (ADR-0006).

Candidate-owned product checks and task verification run on a machine without the token (*Check the results*, or the
tokenless job) on a copy of the candidate tree without `.git`, like the change gate; a job that never ran the command is
GitHub's failure, not the command's: it costs the agent no fix round and the run turns red. The accepted change gate still
runs from the accepted tree with the full candidate and baseline required by ADR-0003.

## Model process and network access

There is no sandbox around a session. The boundary is the machine
(ADR-0006): the agent, its scripts and the
candidate commands run in the `session` job, which has no GitHub permissions and never shares a machine with the GitHub
token. The credential of its session provider and the secrets the owner approved for the task are readable by the session; the response to a
leak is revoking them.

What the engine still owns is the tool allowlist. `--tools` limits the available builtins independently of permission
rules, `--allowedTools` lists what the role may use, and `settings.json` denies `Agent`, `Task`, `Monitor` and
`PowerShell` for every profile. MCP configuration is empty and a profile that lists an MCP or subagent tool is refused.
User and project settings are disabled. Script roles receive no model credential.

A profile has no network key: it may list WebFetch/WebSearch, and a session reaches the network like any process on the
runner. Native slash-command discovery is off and `Skill` is available only when a profile lists it; every session reads
its staged role skill tree from `.session/role/`.

Test commands, Linux requirements and opt-in live-provider evidence are in
[validation](validation.md).

## Sessions without a shell

One contract serves every role; what differs is the tools. The starting prompt and the protocol do not
assume a branch, a commit or a verification command. With `Bash` among its tools a session runs `## Verification`
itself before `done`. Without it (the shaper) it cannot, and `done` means the files the task asks for are written.
Neither layer gets a `Work on branch task/<n>` line: the engine admits the files a session leaves and never reads its
commits (`executor_boundary.import_candidate`, for execution and policy roles alike). Every contract says so and asks for no
commit. The engine runs `## Verification` in the epilogue for everyone.

A shaper reporting `partial` fails the iteration without retry; `after_session`
reads its graph only on `done`. Covered by
`ShaperFailureTest.test_partial_ends_the_iteration_and_the_graph_is_not_read` and
`InputBoundaryTest.test_a_session_without_a_shell_is_not_told_to_branch_commit_or_run_commands`.

## Session secrets

A session sees a secret only when the owner approved its name for that task. Three parts, each with one owner:

- **Pool** (the owner, `session.yml`): one line per secret the loop may ever hand out, in the `env` of the step that runs the
  session (`Run LLM session`), gated on the name: `NAME: ${{ contains(needs.prep.outputs.secrets, '|NAME|') && secrets.NAME || '' }}`.
  Without an approved name the line is empty.
- **Approval** (the owner, per task): the shaper lists `consent.secrets: [NAME…]` (names only); the list is frozen in
  the `consent` request and closing it as completed approves it. `session-settings` outputs `secrets` (`|A|B|`) from that frozen
  text, so two sessions with different consents get different names. A new session of the same task uses the same
  consent; a changed list is a new request.
- **Start** (trusted code): `session-settings` blocks the task with `secret-missing:NAME` when an approved name has no line in
  the session's run step. `stage-inputs` writes the approved names to the trusted `secrets` file and, before any agent code runs,
  `agent.sh` checks that every one is non-empty (pool names that are not approved are already empty by the expression);
  if one is not, the agent does not start, the task is `blocked:
  secret-missing:NAME` and a `capability` request (no value) goes to the owner. Closing it creates nothing.

The GitHub token never reaches the agent. `gate.env_passthrough` in `engine.yml` is a separate owner list for the gate
command only, never for an agent (the tokenless job does not receive it yet).

Script roles receive staged data and their configured command, without a protocol
copy. Existing custom role skills must replace references to `.session/protocol.md`
when updating a loop.

## Session lifecycle and outputs

`session.yml` (displayed as *Session*) runs seven jobs, and *Iteration start* when the session's end starts an iteration.
Every job, step and command has a name that says what it does; the job ids (`prep`, `policy`, `session`, `limit`,
`checks_prep`, `checks`, `epilogue`, `start`) stay the same.

- `prep`, *Prepare the session* (GitHub token, no provider credential): checks AUTOPILOT (`check-autopilot`), loads the session settings (`session-settings`), checks out the engine and
  the worker tree, stages the session (`stage-inputs`) and ships it as an artifact. The executor baseline (which the
  session never receives) and the policy bundle (the engine code, `policy/` and the facts for the policy scripts) go in
  artifacts of their own. All three are pinned by a digest in job outputs.
- `policy`, *Prepare the session inputs (policy scripts)* (`permissions: {}`, no secret, no checkout): checks its downloads
  against the digests, runs `policy/session-state.py` and `policy/session-startup.py` from the bundle
  (`run-policy-scripts`, `policy_inputs.py`), applies the engine's checks to what they print and uploads the validated
  results (files for `.session/`, the bootstrap prompt) pinned by a digest. The job outputs say `ok` or the `error`.
  Bad results: `session` does not start, and `take-results` fails the iteration and rolls policy back. A job that left no
  verdict, or results that did not arrive as pinned, is GitHub's failure: the session is parked and tried again 5, then
  30 minutes on (the third time is an outage), and the iteration goes on.
- `session`, *Run the session* (`permissions: {}`; only the credential of the session's provider and the secrets the owner
  consented to): checks its downloads against the digests, unpacks the staged bundle and the policy script results, checks
  the provider's credential (*Check the <tool> credential*, before any code of the loop or the agent has run on the
  machine; its HTTP status goes to the job output `credential`, and a dead or revoked one starts neither `prepare.sh` nor
  the agent), installs the agent tool (named from the engine's output, for agent sessions only), runs the policy's `prepare.sh` and the role, and packs the results: status files, the working tree
  (`work.tar`) and the session's commits (`commits.bundle`). The agent's code never runs next to the GitHub token.
- `limit`, *Check the usage limit* (`permissions: {}`, no checkout, a fresh runner, only the provider's credential; only
  after an agent that ended with a non-zero exit code): checks the staged bundle against its digest and runs the
  provider's own check of its usage limit (`provider.sh limit`); whether the limit stopped the session and when it resets
  go only to its job outputs.
- `checks_prep`, *Prepare the checks* (GitHub token; only when the session job succeeded): `prepare-checks`
  (`candidate_checks.py`) takes the results in as *Take in results* does, imports the candidate (the same commit: *Take in results*
  keeps the commit on `task/N` that holds the same tree on the same parent), and walks the code *Take in results* is about to walk with every bundle recorded instead of
  run: `## Verification`, the merge up to its push (rebase on the current main, `layer-rules.py`, `check`, the change gate
  from the accepted tree), the shaper's graph and the Policymaker's orders (`graph-rules.py`). The bundles and the engine
  code that runs them are one artifact pinned by a digest in job outputs. Nothing to check (a script or Policymaker session
  without checks, a session that did not end `done`): no artifact, and the next job is skipped.
- `checks`, *Check the results* (`permissions: {}`, no secret, no checkout): checks the download against the digest and
  runs the bundles (`run-checks`, `check_results.run`) as the tokenless job runs one, stopping at the first that fails.
  What they printed (exit code, the start of stdout a reader needs, the end of the output) goes only to the job output
  `results`; the candidate's code runs here and can say what it likes there, as in a Tokenless run.
- `epilogue`, *Take in results* (GitHub token, a fresh runner): `take-results` (`session_finalize.epilogue`) takes the artifact in as data
  (`session_artifact.py`). It refuses a tree with a path that escapes, one written through a link, a special file or an
  oversized file; links and hard links that stay are unpacked unfollowed and refused by the admission below. It checks
  the baseline against the staged digest, reads the commits from the bundle (kept under `refs/session/<issue>/`, never
  merged; it never fetches from the session's repository) and finalizes. Before that it takes in the policy scripts'
  verdict and notes the startup budget they measured (the incident and the comment need the token). A dead or revoked
  provider credential (the session job's output `credential`) parks the session, opens an outage that names the provider
  and turns the run red; the watchdog resumes the session once the owner has closed the outage. Wherever it would
  send a bundle to a Tokenless run, the result of *Check the results* for the same bundle (same digest: same trees,
  baseline and command) stands in (`check_results.accept`, `run_bundle`); anything else (main moved, a bundle nobody
  planned, outputs that do not validate) runs in a Tokenless run, as before. The rebase is reproducible (committer date of
  the candidate), so the same candidate on the same main is the same commit. The run's Summary shows the checks
  (`verification`, `check`, the gate's verdict and reason); Loop status shows them in the task's node.
- `start`, *Iteration start* (`iteration-start.yml`, also called by `watchdog.yml`; only when *Take in results* says a
  start or a goal check is due): *Decide whether the Policymaker runs* (`permissions: {}`, no secret, no checkout) checks
  the facts *Take in results* pinned and runs `policy/policymaker-trigger.py` and the goal gate on them (`run-checks`);
  what they printed goes only to its job outputs. *Start the iteration* (GitHub token, `start-iteration`,
  `iteration_start.py`) takes those outputs in as data and opens the Policymaker or begins the execution phase; for facts
  that changed since, it runs the script or the gate in a Tokenless run.

Any job of a run can upload artifacts, so every artifact a job relies on is pinned by a digest that reached it through
the outputs of the job that made it (`artifact_pin.py`, ADR-0006).

Status files (start, end, exit code, turns, tokens) are trusted as data. A usage limit that parks the loop is not: the
epilogue parks only when the session provider's own check in *Check the usage limit* confirms it, and that check sets
the clock.
Both layers publish final file bytes against their staged baseline as described above; the engine does not read worker
commits or execute worker Git.

The [session protocol](../../.github/loop/session-protocol.md) defines input/output
files, statuses and report field ownership. Agent and script roles use the same
file interfaces; scripts launch no model and consume no instruction tokens.
`timeout` and `--max-turns` enforce time and turn ceilings. Tokens are recorded,
not budgeted; the engine has no money limit. The Policymaker sets its own model,
effort, turns and time in `policy/params.yml`, within the `ceilings` there and the job's limit.

## Session providers

A session starts on the native CLI of one session provider and runs on it to its end: no resumed conversation and no
change of provider mid-session; a session the provider's limit stopped parks and starts afresh, on the same provider,
after the reset (ADR-0008): once, on the provider and model it ran on even if its alias has moved since, never on a guess. A provider that reports no reset time leaves the session parked without a clock; the watchdog asks the provider's `probe_limit()` (optional) on every run and resumes it once the limit is gone. `session_provider.py` is the one place the engine meets an agent CLI: the workflows,
`agent.sh`, the watchdog and the epilogue reach the CLI only through it. Claude (`claude_provider.py`, its shell half
`claude_provider.sh`) is the only provider in the box. Only the owner adds a provider: its code in the engine and its
credential as a repository secret, outside the Policymaker's reach.

A session's provider and model come from one model alias: a name under `models` in `policy/params.yml` for a provider +
model pair (`fable: {provider: claude, model: claude-fable-5-2}`). An execution role names its alias in its profile
(`model`; none: `default`), a task's `model:<alias>` label goes before it, and the Policymaker names its alias in
`policymaker_session.model`. `engine.yml` holds no model. The session starts on that pair (`model_alias.resolve`); an
alias the policy does not have, or one naming a provider the loop does not have, does not start the session (`blocked`,
cause `start:model-alias`). The session report records `provider` and `model`; Loop status and the Session summary show
both.

A provider gives the engine:

- a credential check (`provider.sh credential`): in the session job before the agent starts; a dead or revoked credential
  opens an outage that names the provider (`dead_credential`). The default provider's `probe` also runs on every
  watchdog run;
- its CLI on the session's machine: `provider.sh install VERSION` (the step *Install <tool> <version>*, names from
  `TOOL` and `tool_version`);
- the session (`provider.sh run`, called by `agent.sh`): the model, effort, turn and time limits, prompt and engine
  contract the engine staged, on the provider's own CLI; it exits with the CLI's code. It shows the Session timeline in
  the job log as it goes and writes it to `stream.ndjson`, the `stream` artifact the Session summary is made from;
- the result in the common shape (`result`): the cause in the CLI's own words, whether the session hit the provider's
  usage limit and when that resets, token usage (turns, tokens in and out, cache reads and writes, per model), and how
  much of the provider's 5-hour and 7-day limit was used when it ended, or none measured (the iteration record keeps one
  such snapshot per pass of a session, an explicit `"measured": false` where there was none);
- its own check of a limit the session claims (`provider.sh limit`, in *Check the usage limit*), which alone parks the
  loop and sets the clock;
- optionally, the models it has now (`provider.sh models`, one per line). Only its credential can ask, and that is never
  in a job with the GitHub token, so the engine asks in the session job's credential check, before any code of the loop
  or the agent runs there. The agent's start is held to the list: a model outside it is unavailable, as when
  `provider.sh model` says so (a regular role's task ends `blocked`, `start:model-unavailable`; the Policymaker starts on
  the provider's default model), and the CLI does not run. The list leaves the job as its outputs, and *Take in results*
  keeps it in `.github/loop/data/provider-models.json` (`provider_models.py`): every session of the provider asks again,
  but the file changes only when the answer does (a new list, a changed one, or none any more: a listing that failed
  leaves the provider without a list), and `changed_at` is the check that first saw the answer it holds. The policy check refuses an
  alias a role names whose model is not on its provider's kept list, at the merge of `policy/` and in the Policymaker's
  session, and the Policymaker sees every provider's list (or `null`) and its `changed_at` in `.session/loop-state.json`
  (`provider_models`). A provider without a list gets no such check at the merge; its sessions' start still asks it.
  Claude's list is the ids `GET /v1/models` answers to the subscription token (`claude_provider.models`; none when the call
  fails or the answer is not one complete page). Live test #440 saw 14 ids. Whether the list is the subscription's own or
  the whole catalog is not known, so the policy refuses an alias on an id the list lacks, and the docs claim nothing about
  the plan or about why an id is missing. The credential check makes two `GET /v1/models` calls per session (the probe and
  the list). The cost of these calls against the 5-hour and 7-day limit is not measured: #440 saw no `anthropic-ratelimit-*`
  headers.

`session_provider.py` lists the exact names. The staged `settings.json`, `mcp.json` and `tools` are in Claude Code's
format; the Session timeline uses the event shape of `claude --output-format stream-json`.

### Adding a provider

Only the owner adds a provider, in the engine zone; the Policymaker only picks one through a model alias. To add one:

1. Write its two halves beside the engine's code in `.github/loop/`: `<name>_provider.py` and its shell half (the
   interface is in `session_provider.py`; `claude_provider.py` and `claude_provider.sh` are the worked example) and
   add the module to `PROVIDERS` in `session_provider.py`.
2. Store its credential as a repository secret and wire it in `.github/workflows/session.yml` on the three steps that
   carry `CLAUDE_CODE_OAUTH_TOKEN` (*Check the <tool> credential and its models*, the session step, *Ask <tool> about its usage limit*),
   gated on the provider: `NAME: ${{ needs.prep.outputs.provider == '<name>' && secrets.NAME || '' }}`. It reaches no
   other session and no job that holds the GitHub token. An engine update rewrites `session.yml` and `session_provider.py`:
   wire the secret and add the module to `PROVIDERS` again after one (the provider's own two files stay).
3. Name it in an alias under `models` in `policy/params.yml` (`fast: {provider: <name>, model: <model id>}`).

`run` has to give the engine what a Claude session gives it, so that the owner and the Policymaker see no difference:
the agent's report in `.session/report.md`, the Session timeline live in the log and in `stream.ndjson`, and a `result`
with the cause, the usage limit and its reset, and the token usage. What the session's `result` does not report
(`limits`, `peak_context`, per-model tokens) stays unmeasured, never zero. Whether the session after a limit waits for
the reset or goes to another provider is the loop's policy (its aliases); the engine parks a session and resumes it on
the same provider. `tests/example_provider.py` and `tests/example_provider.sh` are a whole provider with a scripted CLI;
`tests/test_owner_provider.py` runs sessions on it from start to end.

## Model transports

The Claude session provider runs one `claude -p` process per session, and the CLI keeps its prompt cache working. A loop that changes
this, for example to one stateless process per turn, must keep each request an extension of the previous one, because
the cache matches from the start of the request up to a block boundary:

- Stable parts (instructions, schema, profile) go in the system prompt, not in the message that grows.
- Each turn of history is its own content block, with nothing fixed after the newest turn.
- Every process of a session uses the same working directory: the Claude CLI writes that path into its system prompt.
  A new random directory per turn alone drops the read to about 1 200 tokens per turn.
- Cutting history moves its start, so cut in rare batches and never one turn per request.

Check it on a live session: `cache_read_share` in the iteration record should stay far above a few percent.

Files over `large_file_bytes` and binaries go in `.session/artifacts/`; the epilogue
uploads release assets to `iter-NNNN` and lists them in the report. Consumers name
them in `inputs`. Raw session streams use artifact `stream-NNNN-<issue>` and
`stream_retention_iterations` retention (default 8); upload failure does not fail
the session. [Exports](session-exports.md) defines selectors and audit defaults.

The shipped session provider is Claude on `CLAUDE_CODE_OAUTH_TOKEN`, with the credential probe and subscription-limit
parking/reset. Another provider goes behind [the same extension point](#session-providers) and must give the same
guarantees, or setup records the ones the owner gives up.

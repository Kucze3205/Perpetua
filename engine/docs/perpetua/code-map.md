# Finding the right engine code

For an author changing Perpetua, choose a behavior in the table below, open its
implementation and read the linked contract and tests. No full glossary, ADR or
lifecycle read is required before a focused fix. Plugin setup instructions,
the updater and live E2E tooling are indexed in the source repository's README;
they are not part of this copied engine.

Paths below are relative to a loop's repository root. In the plugin source add
`engine/`: `.github/loop/loop.py` means `engine/.github/loop/loop.py`. Setup copies
the contents of that directory to the target root. Documentation links here stay
within that copy.

For a running session, start with `.session/issue.md`, the engine contract in system instructions and
the staged role instructions. Read this map when investigating engine behavior
or preparing an engine-change proposal. The engine remains owner-controlled.

## Sources of truth

| Question | Read |
|---|---|
| What do the domain terms mean? | `CONTEXT.md` at the repository root (copied separately at setup) |
| What must every session read and produce? | [Session protocol](../../.github/loop/session-protocol.md), selected with role-specific sections and supplied in system instructions |
| What may the Policymaker change or order? | [Policymaker contract](../../.github/loop/policymaker.md) |
| How should roles do their work? | `<layer>/protocol.md`, `<layer>/roles/<role>/SKILL.md` (`execution` or `policy`) |
| Which settings are owner-controlled? | `engine.yml`; omitted values fall back to `common.DEFAULTS` |
| Which settings may the Policymaker tune? | `policy/params.yml`, both layers' `profiles.yml` |
| Why did a session or change get this outcome? | Its staged report; [session reports](session-reports.md) and [change records](policy-changes.md) explain provenance |
| How are instructions staged and the machine boundary kept? | [Session boundary](session-boundary.md) |
| Which historical data can a role request? | [Session exports](session-exports.md) |
| How do startup inputs, working memory and historical discovery fit together? | [Session context](session-context.md) |

The engine contract defines formats and ownership. Policy defines methods. Keep
format changes in the contract and implementation together; link to the contract
from role instructions instead of copying its schemas into each role.

## Execution and tests

All Python paths below are in `.github/loop/`. Workflows call `loop.py <command>`; `loop.py` only dispatches, and each
command's code lives in the module named in its row. The engine uses the accepted checkout; files left by a session
(committed or not) enter through `merge.fetch_candidate`.

| Behavior | Implementation entry points | Contract | Tests in `tests/` |
|---|---|---|---|
| Session resolution and staging | `session_start.py` (`resolve`: `session-settings`; `stage`: `stage-inputs`); `release_assets.fetch_inputs` | [Session boundary](session-boundary.md); [session lifecycle](session-boundary.md#session-lifecycle-and-outputs) | `test_session.py`, `test_agent_chain.py` |
| Session finalization, retries and outputs | `session_finalize.py` (`epilogue`: `take-results`, `finalize`); `release_assets.py` (`upload_artifacts`); `closing.py` (`close_out`, successors, dependents); `watchdog.resume` (`resume-after-limit`) | [Session lifecycle and outputs](session-boundary.md#session-lifecycle-and-outputs) | `test_session_finalize.py` |
| The session provider: the one place the engine meets an agent CLI (credential check, install, the session on its native CLI, its result in the common shape, the limit check); Claude is the only one in the box, the owner adds others | `session_provider.py` (the interface, `get`); `claude_provider.py` (`probe`, `models`, `probe_limit`, `result`; `main` answers `credential`, `limit`, `model` and `models` on the session's machines) with its shell half `claude_provider.sh` (staged as `provider.sh`: `install`, `version`, `credential`, `limit`, `model`, `models`, `run`) and `stream_filter.py`; a dead credential in `watchdog.dead_credential`, a confirmed limit in `session_finalize.confirmed_limit` | [Session providers](session-boundary.md#session-providers); ADR-0008 | `test_session_provider.py`, `test_owner_provider.py` (a provider the owner adds: `example_provider.py`, `example_provider.sh`), `test_pure.py`, `test_stream.py`, `test_agent_chain.py`, `test_watchdog.py` |
| Iteration lifecycle and session launch | `iteration_start.start_iteration`; `iteration.instantiate`, `advance`, `close_iteration` | [One iteration](engine.md#one-iteration) | `test_flow.py`, `test_iteration_import.py` |
| The start of an iteration in jobs of the run that found it due: facts bundled with the token, the trigger and the goal gate run without it, the start from the job outputs only; a lost start decided again | `iteration_start.py` (`prepare`, `act`: `start-iteration`, `begin`, `decide`, `lost`, `check_goal`), `check_results.ship`, `iteration-start.yml` | [One iteration](engine.md#one-iteration); [Session boundary](session-boundary.md#session-lifecycle-and-outputs); ADR-0006 | `test_iteration_start.py`, `test_flow_goal.py`, `test_static.py` |
| Task validation, dependencies, inputs and frozen graph | `task_graph.validate_tasks`, `create_tasks`, `read`, `width`; `iteration.validate_tasks` adds `policy/graph-rules.py` | [Task graph format](../../.github/loop/task-graph.md) | `test_task_graph.py`, `test_flow.py` |
| Candidate checks, change gate, evaluator verification | `merge.py` (`merge_branch`, `settle_verification`); `iteration.run_gate`, `owner_gate.py` (`verdict`: the owner's reserved paths), `check_results.run_bundle`, `common.run_tokenless` | [Output admission](session-boundary.md#output-admission); [change gate](engine.md#the-change-gate) | `test_merge.py`, `test_flow_gate.py`, `test_flow_owner_paths.py`, `test_change_records.py` |
| Policymaker triggers, orders and policy phases | `iteration_start.start_policymaker`, `policymaker_due`; `policy_apply.py` (`apply_policy`) | [Policymaker contract](../../.github/loop/policymaker.md); [layered activation](managed-resources.md#layered-activation-and-recovery) | `test_flow_policymaker.py`, `test_policy_admission.py`, `test_activation.py` |
| Policymaker session profile: its model alias, effort, turns and time from `policy/params.yml` `policymaker_session`, its permissions from `engine.yml` | `policymaker_session.py` (`profile`, `profile_of`), used by `session_start.py` and `merge.py` | [Policymaker contract](../../.github/loop/policymaker.md) | `test_exports.py`, `test_session.py` |
| Model alias: a name under `models` in `policy/params.yml` for one session provider + model pair; the session starts on the pair its alias names | `model_alias.py` (`resolve`), used by `session_start.py` (`session_options`) | [Session providers](session-boundary.md#session-providers) | `test_session.py` |
| A provider's list of the models it has now (optional `provider.sh models`): asked in the session job's credential check, held against the agent's start in `agent.sh`, kept by "Take in results", refused at the merge, shown to the Policymaker | `provider_models.py` (`record`, `lists`, `refusal`), used by `session_finalize.py` (`epilogue`), `policy_check.py` (`available_models`) and `session_start.py` (`stage`) | [Session providers](session-boundary.md#session-providers) | `test_owner_provider.py` (`ModelListTest`), `test_policy_check.py` (`ProviderModelsTest`) |
| Owner consent and approved secrets | `owner_requests.consent_status`, `secrets_of_consent`, `limits_exceeded`; `session_start.secret_pool`, `stage`; `session_finalize.finalize` | [Owner requests](engine.md#owner-requests); [session secrets](session-boundary.md#session-secrets) | `test_flow_consent.py` |
| Goal gate and owner confirmation | `iteration_start.check_goal`; `request_continuation.on_request_closed` | [The goal gate](engine.md#the-goal-gate-and-the-end) | `test_flow_goal.py` |
| Owner requests | `owner_requests.open_request`, `process_proposals`, `settle`; `request_continuation.py` (`on_request_closed`, `sweep_requests`) | [Owner requests](engine.md#owner-requests) | `test_owner_requests.py` |
| Reports and the suggestion archive | `session_reports.py`; `session_record.py` (the record of a session and the iteration's token totals, with cache read per turn); `policy/session-state.py`; report parsing/publication in `common.py` | [Session reports](session-reports.md) | `test_reports.py`, `test_pure.py`, `test_session_record.py` |
| Session timeline (live job log) and Session summary (run Summary, written by `session_finalize.epilogue`) | `stream_filter.Live`; `session_summary.py` | [Session reports](session-reports.md) | `test_stream.py`, `test_session_summary.py` |
| Loop status: the pinned issue the engine overwrites after each session, owner answer and watchdog check | `loop_status.py` (`refresh`), called by `loop.main` | [Loop status](engine.md#loop-status) | `test_loop_status.py` |
| Fresh-template integration (simulated GitHub/provider) | `setup_roles.py`, `loop.py`, `iteration.py` | [Validation](validation.md) | `test_template_flow.py` |
| Setup role registration and baseline validation | `setup_roles.prepare`, `install`, `validate` | [New-loop setup](managed-resources.md#new-loop-setup) | `test_setup_roles.py` |
| Managed definitions, locations and revision identity | `managed_resources.py`; `policy/layer-rules.py`, `policy/graph-rules.py` | [Managed definitions](managed-resources.md) | `test_layered_resources.py`, `test_merge.py` |
| Policy check: unknown `policy/params.yml` fields, shaper, `layer-rules`, the output of the policy scripts and of a script shaper on facts the engine builds (rules in `RULES`, run on any tree) | `policy_check.py` (`reasons`, `fix`, `REPAIRS`; `--session` is the Policymaker's command), defaults in `common.PARAMS_DEFAULTS`, used by `merge.py` | [Layer rules and activation validation](managed-resources.md#layer-rules-and-activation-validation) | `test_policy_check.py` |
| Rollback of `policy/`: its target (the last closed iteration, never past the last engine update, the `engine-update` tag, else `setup-baseline`) and its policy check; a refused target holds the iterations until `policy/` changes and passes | `policy_rollback.py` (`target`, `refused`, `held`), called by `iteration.revert_policy` and `policy_hold.start_ok` | [Layered activation and recovery](managed-resources.md#layered-activation-and-recovery) | `test_policy_rollback.py` |
| The check at the start of an iteration: a failing policy holds the iterations and asks the owner once (reusable hold and release) | `policy_hold.py` (`start_ok`, `plan`, `hold`, `release`), called by `iteration_start.start_iteration` and `prepare` | [Layer rules and activation validation](managed-resources.md#layer-rules-and-activation-validation) | `test_policy_hold.py` |
| Accepted-change and verifier records | `iteration.record_change`, `record_verification` | [Change provenance](policy-changes.md) | `test_change_records.py` |
| Historical input staging and recipient views | `session_exports.py`, `session_inputs.py` | [Session exports](session-exports.md) | `test_exports.py`, `test_input_boundary.py` |
| Startup notices (the reads, prompt and estimate are `policy/session-startup.py`) and offline history | `session_context.py`, `session_startup.py` | [Session context](session-context.md) | `test_context.py` |
| The policy scripts of a session's inputs in a job without the token; artifacts pinned by digest | `policy_inputs.py` (`pack`, `run`: `run-policy-scripts`, `refusal`), `policy_script.py` (a script's run and the checks of its output), `artifact_pin.py` | [Session boundary](session-boundary.md#session-lifecycle-and-outputs); ADR-0006 | `test_policy_inputs.py`, `test_context.py`, `test_static.py` |
| The checks of a session's results in jobs of its run: planned with the token, run without it, results only from job outputs; a bundle not checked there goes to a Tokenless run | `candidate_checks.py` (`prepare-checks`: the walk of `finalize` under planning), `check_results.py` (`run_bundle`, `run_command`, `accept`, `run`: `run-checks`), `merge.attempt` | [Session boundary](session-boundary.md#session-lifecycle-and-outputs); ADR-0006 | `test_check_results.py`, `test_merge.py`, `test_static.py` |
| Isolation, credentials and data-only admission; the session artifact | `session_security.py`, `executor_boundary.py`, `session_artifact.py`, `agent.sh` | [Session boundary](session-boundary.md) | `test_security.py`, `test_session_artifact.py`, `test_static.py` |
| Recovery and parked sessions | `loop.watch`; `watchdog.py` (`drive`, `resume`, `park`); `stream_filter.py` (a rejected limit ends a Claude session) | [The watchdog](engine.md#the-watchdog) | `test_watchdog.py`, `test_stream.py` |
| A passing GitHub failure (a 5xx, a lost connection, a job that never ran) is asked again or parked, never taken for a fault of the policy or the agent | `github_retry.py` (used by `common.gh`); `watchdog.stage_failed` (`stage-failed`, the job *Try the session again later*) | [The watchdog](engine.md#the-watchdog) | `test_github_retry.py`, `test_watchdog.py`, `test_static.py` |
| Session time-left hook (PostToolUse: minutes until `SESSION_END`) | `remaining.py`, installed by `session_security.py`, copied by `session_start.stage` | [Session boundary](session-boundary.md) | `test_session.py`, `test_stream.py` |

`managed_resources.py` describes the managed definition tree and its role, prompt,
configuration, admission, revision and restore boundaries. See
[managed definitions](managed-resources.md) for the supported layout and activation contract.
`common.py` owns shared configuration, GitHub and git operations. Tests replace
GitHub operations with `tests/fakes.py` and use real temporary git repositories.
Shared test preparation lives beside the suites, without importing test cases:
`session_fixtures.py` supplies `SessionCase`, its `work()` staging checkout,
`LayeredSessionCase` and `read`; `flow_fixtures.py` supplies `Flow` for iteration
scenarios; `gate_fixtures.py` holds the script gate and `proposal_fixtures.py` a
shared suggestion. Scenario-specific data, such as the secret pool workflow,
stays with its tests. For a new secrets regression start with
`test_flow_consent.py` and `flow_fixtures.py`; for session context start with
`test_context.py` and `session_fixtures.py`, then follow either to `fakes.py`
only when changing the underlying world.
`test_iteration_import.py` deliberately runs selected lifecycle and Policymaker
scenarios in a child process after reloading `iteration`; it tests fresh imports
without contaminating the other suites.

For a new graph rule, read `task_graph.py` and `test_task_graph.py`, then the
shaper-to-record scenario in `test_flow.py` if the rule affects execution. Before
this split, that work required navigating `iteration.py` alongside lifecycle,
policy-phase and owner-request rules, then finding graph tests in `test_pure.py`.
Consent rules now lead directly to `owner_requests.py`; export rules still lead
to `session_exports.py`. Neither requires reading unrelated session-finalization
or recovery code.

## Names and commit messages the owner sees

Only displayed names are contract: workflow files and job ids stay (`session.yml`, `prep`, `session`, `epilogue`), so a
loop set up earlier keeps its files. Workflow, job and step names say what the thing does in plain English and never
name a provider; the tool a session installs is named from the engine's output (`session-settings`: `tool`,
`tool_version`). `test_static.py` checks that every step has a name.

`loop.py` commands: `check-autopilot`, `session-settings`, `stage-inputs`, `take-results`,
`watch`, `resume-after-limit`. The engine sets its own git identity on every call that writes history
(`git_identity.py`, used by `common.git` and by the admission of session output); no command configures git. With
`author` in `engine.yml` the owner is author and committer of every commit of the loop; without it the admission commit
is by `executor` and the engine's own commits by the Actions bot.

Commits on the default branch read `<who> #<n>: <what>`, where *who* is the role or the engine step that writes:

| Message | Written by |
|---|---|
| `<role> #N: <task title>` | the admission of a session's files (the title comes from the issue, never from the session) |
| `epilogue #N: session report` (files in the body) | the session's report, suggestion outbox and, for an unfinished session, its journal: one commit |
| `epilogue #N: startup budget notice` | the budget notice written for a session (from the policy scripts' results) / consumed after it |
| `iteration K: task graph`, `iteration K: record (<status>)`, `iteration K: goal reached (gate)`, `iteration K: roll back policy to <sha>` | the iteration |
| `owner-request #N: frozen`, `owner-request #N: engine change: <what>` | an owner request |
| `owner-answer #N: <status>`, `owner-answer #N: accepted <kind>`, `owner-answer #N: goal reached` | the engine applying the owner's answer |

The tokenless bundle travels on `refs/tokenless/<key>`, outside the branches, and is deleted after the run: it is in no
branch list and no history. The run is named `Tokenless: <purpose> [<key>]`; the key is how the engine finds its run.

## Run the relevant tests

From the **plugin source root**, choose a test file from the table:

```sh
python -m unittest discover -s engine/.github/loop/tests -p test_merge.py
```

From the **installed loop root**, omit `engine/`:

```sh
python -m unittest discover -s .github/loop/tests -p test_merge.py
```

Repeat with the other named files for the behavior you changed. Omit `-p` and its
filename to run the engine suite. Use `python3` if needed. Python with PyYAML and
git on PATH are required; some checks also use a POSIX shell.
The engine tests run only on Linux: on Windows they stop at once with a pointer to
WSL (Ubuntu-24.04). For Linux packages,
kernel settings, the pinned CLI and opt-in live-provider checks, follow
[validation](validation.md). A skip leaves that check unverified. Local suites
simulate GitHub/provider outputs and never arm a real loop.

When moving code or tests, update this table in the same change so each route
still reaches its implementation, contract and checks.

## Details that are easy to misread

- `task_graph.py` validates and materializes tasks, wires blocking and consent,
  resolves input references and saves the frozen graph. It imports neither
  `iteration` nor `loop`. `iteration.instantiate` validates and saves first,
  updates phase/statistics second, then launches sessions. Policymaker orders use
  the same graph implementation while their phase handling stays in `iteration`.
- `owner_requests.py` owns request creation, frozen proposals and consent rules;
  `request_continuation.on_request_closed` owns the resulting continuation. Startup checks consent
  again during staging so a changed profile or decision cannot use a stale check.
- `iteration.begin_work` imports and calls `policy_apply.apply_policy` when work begins.
  This local import (like `merge.Tree` and `closing.close_out` in `iteration`)
  keeps the dependency explicit; `iteration` and those modules still depend on each other.
- A Policymaker session's iteration label identifies its trigger. Policy changes
  take effect when its pass ends (or at the end of the policy phase); implementation-layer
  orders start in the execution phase. Completion and
  application are distinct events.
- Graph `width` measures the largest dependency-depth level. It is a record
  statistic, not a concurrency cap or a prediction of simultaneous running jobs.
- `iteration.evaluator_rev` is a legacy comma-separated hash string for state
  and iteration records; `managed_resources.evaluator_revision` maps paths to hashes for
  change and verification records. Preserve these persisted shapes unless migrating
  their readers and schema deliberately.

## Plugin E2E tool

In the plugin source, [`e2e/README.md`](../../../e2e/README.md) owns the live
experiment procedure and offline replay instructions. `e2e/live.py` dispatches
commands; `experiment.py` controls the real loop, `collection.py` downloads
evidence, and `analysis.py` computes reports from saved data. For a statistic fix,
start with `analysis.py` and the saved collection; use `live.py analyze OUT`
without GitHub or local live-run state. Tests: `python -m unittest discover -s e2e`.
These tools are not copied into a loop repository by setup.

# Managed definitions

The engine-owned `.github/loop/managed_resources.py` defines the supported
layered format. Configuration loading, role resolution, staging, admission,
iteration revisions and rollback use this boundary.

New templates declare `resources: {format: layered}`. Omission uses that same
format; explicit legacy formats are rejected. Existing loops keep their own
versioned engine. Explicit plugin updates are separate from format migration;
see [setup and updates](engine.md#setup-and-updates).

## Active definitions

The execution layer uses `execution/profiles.yml`, `execution/roles/<role>/`,
`execution/protocol.md`, and `execution/prompts/role.md`. The policy layer uses
`policy/profiles.yml`, `policy/roles/<role>/`, `policy/protocol.md`, and
`policy/prompts/role.md`. `policy/prompts/policymaker.md` supplies the Policymaker
bootstrap template. Shared managed parameters remain in `policy/params.yml`;
the engine-invoked measurement remains in `policy/evaluator/` (or the accepted
`evaluator_paths`). The measurement is separate from its maintaining role.

Role skills may declare `startup` reads and default `exports` in their frontmatter.
The Policymaker controls these declarations, including its own. See
[Session context](session-context.md) for working memory, historical discovery and
the nonblocking startup budget.

A profile file maps role names to permission profiles, with the same tool,
network, write and session tuning fields as before. Its location assigns the
execution layer; profiles must not provide a `layer` field. For example:

```yaml
# execution/profiles.yml
builder:
  tools: [Read, Write]
  write: [src/**]
# policy/profiles.yml (a separate file)
audit:
  tools: [Read]
  write: [audit/**]
```

The catalog rejects duplicate YAML keys, a role appearing in both profile
files, conflicting skill directories, redirected definitions (including skill
and reference symlinks), explicit layer overrides, and policy
roles selected as the execution shaper. The configured shaper belongs to
execution; `audit`, `evaluator` (maintenance), and the configured verifier role
belong to policy. Other goal roles are installed in execution; additional
policy roles may be installed in the policy profile file. Skill
materials without a profile are not advertised as roles.

The Policymaker is always a policy role. Its permission profile remains owned
by `engine.yml` (its session's model, effort, turns and time are its own, in `policy/params.yml`); it cannot
be supplied in either profile file. Its mutable local skill lives at
`policy/roles/policymaker/SKILL.md`. The default engine profile permits writes
to both managed roots. Explicit owner `policymaker.write`
restrictions override this default. It may create and edit local definitions
in either layer, including its own skill. Protected engine paths and evaluator
ownership/independent verification still take precedence.

The engine stages each model role's complete local skill and references at
`.session/role/`, including the Policymaker. Staging
uses the accepted checkout and the selected layer, with no fallback to the
other layer and no writes to global skill installations. Script roles receive
their own profile's command. Layer selection does not grant additional tools
or network permissions: profiles retain independent permissions and existing
accepted-limit checks. Filesystem isolation and output admission have their
contract in [session boundary](session-boundary.md#output-admission).

Execution roles cannot admit changes to managed definitions even if their
`write` patterns include those locations; they use suggestions instead.
Permitted definition changes in either root are managed changes, bypassing
the product change gate while preserving separate evaluator verification.
The engine rejects an ambiguous candidate catalog before publication. Products
continue through protected/write checks and the accepted-tree change gate.

## Layer rules and activation validation

All of the following is one **policy check** (`policy_check.reasons(tree, activation)`): its rules each return the reasons a
tree's definitions are refused, and a merge of a change to `execution/` or `policy/` reports all of them (`invalid-resources`).
`policy/params.yml` holds only the engine's knobs, the fields with a default in `common.PARAMS_DEFAULTS` (any key under
`models`, whose keys are the policy's aliases): a field the engine does not read, such as `context.foo` or the removed
`limits.merge_conflict_retries`, fails the check; the policy keeps its own knobs in its own files in `policy/`.
A rule may carry a repair (`policy_check.REPAIRS`, rule to `repair(cwd)` returning fixes `{file, field, value, reason}`):
`policy_check.fix(tree)` runs the repairs, then the check, and returns the fixes and the reasons still refusing. The
repair of `unknown_params` deletes only the field's lines (comments and order stay; a section left empty goes too; a field
in flow style stays and is refused). The engine update runs it as `python3 .github/loop/policy_check.py --fix`, without
the rules that need the tokenless job (`NEEDS_GITHUB`).

The engine checks the structure of the catalog (valid YAML, role names, one profile per role, no `layer` field, no links,
no Policymaker profile in a layer) and the shaper: `shaper` in `policy/params.yml` must name a role with an execution
profile and a complete skill (or, for `agent: false`, a `command`); outside setup it is never unset. Which layer a role
belongs to is `policy/layer-rules.py`: the engine writes the catalog as facts, the script runs in the tokenless job (the
Policymaker's session runs the same script on its own machine for the policy check, `policy_check.py`; the merge decides) and
prints `{"errors": [...]}` (at most 20 strings of 300 characters). The shipped script requires `audit`, `evaluator` and the
verifier in the policy layer and refuses a skill directory in the wrong or both layers. A change to `execution/` or
`policy/` merges only if the engine and the script, run from the active `policy/`, find no error; a change to the script
applies from the next change. Invalid output is not an error list: it fails the iteration and rolls `execution/` and `policy/` back.

Likewise `policy/graph-rules.py`, when present, adds task-graph rules: facts `{tasks, ordered, taken, roles}`, answer
`{"errors": [...]}`. It runs only for a graph the engine accepted, so policy can refuse more and never less.

**The check at the start of an iteration.** Every start that would open an iteration first runs the policy check on the default
branch (`policy_hold.start_ok`). A failing check opens no iteration and opens one owner request listing the reasons and what to
fix (`policy_hold.hold`, one request per `ref`, so the next starts open no more); the iterations stay held, and once the check
passes the next start closes the request (`policy_hold.release`) and opens the iteration, with nothing asked of the owner. A check
that could not run because GitHub or the tokenless job failed is an outage, not a policy error: no request, no iteration, the next
start tries again. `hold` and `release` are not tied to this check: a refused rollback of `policy/` holds with its own `ref` (see below).
The check's policy scripts run with the trigger in *Decide whether the Policymaker runs* (`policy_hold.plan`, recorded by
`iteration_start.prepare`), not in Tokenless runs of their own; its runs are named `policy check: ...` wherever they run.
A policy script whose answer the check sees wrong on its sample facts holds the start for the owner; one wrong only on the
real facts fails the iteration and rolls `policy/` back, as before.

Open working assumption (not a decision, #416): the owner's manual edit of `policy/params.yml` on the default branch is checked
only at the start of an iteration, not at the push. A check at the push, if the owner wants one, is a separate change; nothing
here prevents it.

The check also runs the tree's own policy scripts (`policymaker-trigger.py`, `session-state.py`, `session-startup.py`,
`graph-rules.py`, a changed `layer-rules.py`) and a script shaper's command on facts the engine builds for a loop that has
closed no iteration, as the engine runs them (no token, the same time and output limits), and refuses an output the run
of an iteration would refuse, by the same rule (`iteration_start.trigger_reason`, `session_context.accepted`,
`session_startup.accepted`, `iteration.policy_errors`, `iteration.validate_tasks` for the shaper's `.session/tasks.json`).
It checks that the engine runs what the policy holds, not what it decides: a script that fails only on real data still
fails the iteration that runs it. While "Prepare the checks" plans, the scripts are recorded and their stand-in output
is no reason.

## Layered activation and recovery

A layered revision has a `layered-v1:` identity over both managed roots and the
accepted evaluator paths. Change records in the iteration record carry this same before/after identity;
historical iteration records remain readable.

A finished Policymaker pass queues its entire candidate for the pass boundary
(with `"merge": "later"`, the end of the policy phase). Only `apply_policy` activates that candidate. Independent
evaluator verification and owner acceptance can release a held candidate back
to that queue, but neither completion activates it. At the
boundary the engine rechecks the pinned evaluator snapshot, permissions,
accepted-tree change gate and complete shaper profile/skill before publishing
the candidate in one ref update. Pending, rejected or stale
verification and failed publication
leave the accepted set in force. Products in a mixed candidate stay with the
same candidate and retain their gate requirements.

Rollback restores both roots and accepted evaluator paths from the last closed
iteration's commit, or `setup-baseline` before the first closed iteration. It
never goes back past the last engine update (`policy_rollback.target`): when that
commit is older than the update, the target is the update's own state, marked by
the `engine-update` tag the update procedure leaves (`engine_update.py mark`); a
loop without the tag keeps `setup-baseline` as its boundary. The target must pass
the policy check on its own tree (`policy_rollback.refused`; the rules that run
policy scripts are left to the next start, which checks what the rollback left).
One that does not is not rolled back to: nothing changes on the default branch,
and the iterations hold with one owner request (`policy_hold.hold`, its ref
carrying the policy revision of the moment). The next start that finds `policy/`
changed closes it and checks the changed policy as any start does; the owner
closing it lets the iterations start on `policy/` as it is. It
restores deleted definitions and removes newly added definitions, retaining
products, reports and Git history. Quiet time, consecutive failed
Policymaker sessions and owner-wait accounting retain their existing rules. A third trigger: an iteration closed
without a record, or failed on invalid policy-supplied data (for example, a shaper that wrote no valid task graph),
rolls both roots back and opens a `notice` that the next Policymaker session sees.

## New-loop setup

The shipped template has an empty `execution/profiles.yml`, no execution skills and no selected shaper; the policy layer ships the Policymaker, audit, evaluator and evaluator-verifier skills with their profiles. `setup_roles.py prepare` checks this fresh state before the setup branch is committed; it does not convert definitions or change the plugin installation.

The setup map writes each execution role's complete skill in `execution/roles/<role>/`, inspired by the Skill reference library (Matt Pocock's skills) rather than copied from it. `setup_roles.py install` then registers the explicitly supplied profile for a skill already written in one layer; it copies nothing. The shipped policy roles are edited in place when the goal needs it. Policymaker instructions are local to policy, while its permissions stay owner-controlled.

Rules for a role: one responsibility (do not combine skills "just in case"); a narrow `write`, only the paths the role produces; no tool beyond what the owner accepted (`limits` in `engine.yml`); no `gh` and no token, since the engine does the rest. A model role is a `SKILL.md` with `name` and `description` frontmatter and sections for method, output (checkable items) and never. Protocol: the engine contract in system instructions; terms: `CONTEXT.md`.

Before enabling execution, `setup_roles.py validate --baseline setup-baseline` requires all required policy roles, local skills and layer instructions, valid profiles within accepted limits, and a clean accepted baseline whose managed definitions and configuration match HEAD. The shaper must be selected and be a complete execution role: `prepare` requires a fresh engine without one, and setup selects it before `validate`. Every local managed definition and skill reference must also exist with matching content in that commit, including files hidden by ignore rules; ignored work products outside managed definitions remain allowed. It prints the common managed revision without starting any session. The setup notes contain the selection and arming procedure. This is fresh-setup validation; it does not migrate formats or reconfigure an existing loop.

## Ownership after arming

These are the shipped boundaries after arming. The owner's ability to change architecture during setup gives the
Policymaker no additional authority. Any owner-chosen change to these boundaries must be explicit, implemented and
documented during setup; otherwise they remain in force.

| Zone | Contents | Changed by |
|---|---|---|
| Workflows | `.github/workflows/` | the owner only (the loop's token cannot write them) |
| Engine scripts and config | `.github/loop/`, `engine.yml`, `ENGINE_VERSION` | the owner only (the loop may ask through a `question` request); sessions cannot write them (`protected`) |
| Managed definitions | `execution/`, `policy/` | the Policymaker, with evaluator changes delegated as below; merged without the change gate, still within the role's `write` paths |
| Audit and journal | `audit/`, `journal/` | the audit role (`audit/`), the journal role (the generic orchestrator, when installed) (`journal/`); merged without the change gate, still within each role's `write` paths |
| Evaluator | `policy/evaluator/` | only a role whose profile has `owns_evaluator`, ordered only by the Policymaker, and only after the evaluator verifier passes |
| Records and goal | `iterations/`, `goal/`, `GOAL_REACHED` | the engine only, except goal files the setup map writes before arming; the owner accepts what goes into `goal/` |
| Work | everything else | task sessions, through the change gate |

The Policymaker never touches the engine, the goal gate, `AUTOPILOT` or a token. `AUTOPILOT` (repository variable) is the
owner's switch; it is the first condition of every workflow and anything but a literal `on` means stop.

## Setup baseline after an engine change

`validate --baseline <tag>` compares the revision of the managed definitions (`execution/`, `policy/`, evaluator paths) at `HEAD` with the one in the tag's commit, and `engine.yml` and `goal/` file by file; it does not compare commit SHAs. Two operations follow:

- **Engine fix after arming**: a commit changing only `.github/loop/` (scripts, tests). The tag stays; validation passes.
- **Definition change**: a change to `execution/`, `policy/`, `engine.yml` or `goal/`. Validation fails until a new `setup-baseline` tag is agreed with the owner.

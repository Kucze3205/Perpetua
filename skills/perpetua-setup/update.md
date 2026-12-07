Update the loop in this repository to this plugin's engine (`SKILL_DIR/engine`; `SKILL_DIR` is defined in `SKILL.md`). Terms are defined in the loop's `CONTEXT.md`.

The engine was copied into the loop at setup and has changed on both sides since: Perpetua released fixes, and the loop (its owner, its engine-change PRs, its Policymaker) changed its own copy. `SKILL_DIR/engine_update.py` merges the two with git's three-way merge. The base is the untouched engine kept on the loop's `perpetua/engine` branch; a loop without it cannot be updated. You run it, resolve what git cannot, check, and publish. The owner only confirms a moved setup baseline.

Run every command in the loop repository root. Use `python3`, or `python` where that is the interpreter. Quote paths: on Windows they contain `C:\`.

## 1. Preflight (read-only)

Stop at the first failure and say what to fix, in one line each:

- a git work tree with a clean status, on the default branch, equal to `origin` after `git fetch` (`gh repo view --json nameWithOwner,defaultBranchRef`), with `ENGINE_VERSION` in the root
- `gh auth status` is logged in, and `gh api repos/{owner}/{repo} --jq .permissions` shows `push` and `admin`. A cloud session usually lacks them: then do steps 2–6 on a pushed branch and hand the owner steps 7–9 as copyable commands.
- `SKILL_DIR/engine/ENGINE_VERSION` exists. Say both versions: the loop's and the plugin's.

## 2. Pause the loop

Read `gh variable get AUTOPILOT` and remember it. If it is `on`, set it to `off`. Wait until no `session`, `resume`, `owner-request` or `watchdog` run is queued or in progress (`gh run list --status in_progress` and `--status queued`); check every few minutes and tell the owner what you are waiting for. A session that finishes meanwhile merges into the default branch, so pull before the next step.

## 3. Merge

```sh
git switch -c perpetua/update
python3 SKILL_DIR/engine_update.py merge SKILL_DIR/engine
```

It prints a JSON report: `from`/`to` versions, `base`, `snapshot` (the new untouched engine commit), `status`, the changed paths split into `engine`, `workflows` and `definitions`, and `routed` (a routed fork's files it removed, and the files still naming them; step 4). Nothing is committed or pushed.

- `up-to-date`: nothing to merge. Switch back, delete the branch, restore `AUTOPILOT` (step 8) and report. If the plugin's version equals the loop's, the owner probably has to update the plugin first (`claude plugin update kucze@kucze`, then restart the client).
- `merged` or `conflicts`: continue.

## 4. Resolve conflicts

Every path in `conflicts` holds git conflict markers. For each, read both intents: `git diff <base> <snapshot> -- <path>` is what Perpetua changed, `git diff <base> HEAD -- <path>` is what the loop changed. Write the result that keeps both:

- Engine code and docs (`.github/loop/`, `docs/perpetua/`): take Perpetua's change and keep the loop's own additions. Where the loop had fixed the same problem its own way, prefer Perpetua's fix unless that drops loop behavior the owner depends on; then keep the loop's and say so.
- Definitions (`policy/`, `execution/`, `engine.yml`, `goal/`): the loop's values are decisions of its owner and Policymaker; keep them. Add what Perpetua introduced (new keys, sections, rules, scripts such as `policy/prepare.sh` (machine preparation; a loop's own `.github/loop/prepare.sh` content moves there), `policy/policymaker-trigger.py`, `policy/session-state.py`, `policy/session-startup.py` and `policy/layer-rules.py` (the layer and activation rules the engine no longer holds; `policy/graph-rules.py` is optional and only adds task-graph refusals); when `policy/session-state.py` is added, the suggestion handling now in it replaces the engine's: the engine only archives raw outboxes, decisions go in `policy/suggestion-decisions.json`), with Perpetua's defaults. `startup_token_warning`, `policymaker_only_roles` and `params.stream_retention_iterations` move from `engine.yml` to `policy/params.yml` (keep the loop's values there), as do the `limits`, `cadence` (policy may only be stricter than the owner's) and `audit_exports_window` keys.
- Workflows (`.github/workflows/`): keep the loop's secrets, environments and runners; take Perpetua's logic.
- A loop on the routed fork (ConnectWithLabview: its own session runtime, tool broker, provider adapters and pool; the
  engine never had them, a session runs on its provider's own CLI): `merge` already removed the fork's modules, workflows
  and the tests that name them (`routed.removed`); another loop loses nothing. `routed.references` lists the files under
  `.github/` that still name one of them or a setting only the fork reads (`context_ceilings`, `LOOP_BROKER_INTEGRATION`): edit each so nothing runs or imports them (an engine file and `session.yml`: Perpetua's version, keeping
  the loop's secrets and runners; a step of the loop's own workflow that runs a removed module: delete the step; a workflow
  left with no steps: delete it). Delete the comments of `policy/params.yml` and `engine.yml` that describe routing,
  `provider_pool` or `context`: `check` moves the settings, not their comments. The fork's state branch `loop-runtime` is
  not read any more; deleting it is the owner's call: list it in the report.
- `ENGINE_VERSION`: Perpetua's.

Whether or not `policy/params.yml` conflicts: the engine runs no iteration without a shaper. If `shaper` is `null` or missing, set it to the execution role that plans iterations, with a complete skill or a `command` (the loop's orchestrator if it has one, else the role the Policymaker's skill or working memory names), and list it in the report; ask the owner only if no such role exists. Step 8's `validate` refuses the loop without one.

Decide routine cases yourself and list them in the report. Ask the owner only when keeping one side visibly removes something the other relies on. No markers may remain: `git grep -nE '^(<<<<<<<|=======|>>>>>>>)( |$)'` is empty. Stage the results.

## 5. Check

- `python3 SKILL_DIR/engine_update.py check`: the engine's policy check on the merged definitions, repairing what its rules can (today: it removes the `policy/params.yml` fields the new engine no longer reads, e.g. `limits.merge_conflict_retries` and `limits.backoff_hours`; and it migrates a loop from before a model alias was a provider + model pair, every model staying what it was: an alias that is a bare model becomes `{provider: claude, model: <id>}`, a model id in `policymaker_session.model` becomes the alias of that model (a new alias named like the id when none has it), and `policymaker.model` and `policymaker_session_ceilings` leave `engine.yml`, the old `policymaker.model` moving to `policymaker_session.model` when the policy names none; and a routed fork's `routing.tasks` becomes model aliases: each class's first candidate of a provider the loop has (in the box only `claude`) is the alias its roles name in their profiles (`model`; a role without a class of its own is in `default`) and the Policymaker in `policymaker_session.model`, while `provider_pool` and `context_ceilings` leave `engine.yml` and `context` leaves the params; it touches no other line). Each `routing.tasks.<class>` fix names the dropped candidates (Codex, Copilot, ...): list them in the report; adding such a provider is the owner's decision, not the update's. It prints JSON: `fixes` (file, field, value, reason; list each one in the report), `definitions` (the files it changed: they join the list of step 8), `reasons` and `status`. Stage the repaired files. Exit 1 / `refused`: the reasons are what no rule can repair (a shaper naming a role without a skill, ...). Do not commit. Show the owner the reasons as a request to fix them (a policy decision is theirs), apply their answer, run `check` again, and go on only when it passes. The rule that runs `policy/layer-rules.py` needs a running loop, so `check` lists it under `skipped`; the first iteration start runs it.
- `python3 -m unittest discover -s .github/loop/tests` (needs `git`, `bash` and `pyyaml`; no container or namespace support).
  Fix failures the merge caused. Report environment skips separately; a skip is not a pass.

## 6. Commit

Commit as `Perpetua engine update <from> → <to>` with the resolved conflicts and the repairs of `check` listed in the body. Push `perpetua/update`.

## 7. Publish

```sh
git switch <default> && git merge --ff-only perpetua/update && git push origin <default>
git push origin <snapshot>:refs/heads/perpetua/engine
git branch -d perpetua/update && git push origin --delete perpetua/update
python3 SKILL_DIR/engine_update.py mark && git push -f origin engine-update
```

`mark` tags the published update (HEAD of the default branch) `engine-update`: the engine never rolls `policy/` back to a state older than it, so a field the update removed cannot come back. A loop without the tag falls back to `setup-baseline`.

If the default branch moved meanwhile, rebase `perpetua/update` onto it and re-run step 5 before merging. Without push to the default branch, the owner merges `perpetua/update` and pushes the snapshot line, then runs the `mark` line on the default branch at the merged update.

## 8. Baseline and restart

If the merge report's `definitions` or the `check` report's is not empty, the managed definitions changed and `setup-baseline` must move. Show the owner that list and ask once to move it. On yes: `git tag -f setup-baseline HEAD && git push -f origin setup-baseline`. A change outside the definitions keeps the tag. Either way `python3 .github/loop/setup_roles.py validate --baseline setup-baseline` must pass.

Restore `AUTOPILOT` to the value from step 2. If it is `on`, run `gh workflow run watchdog.yml`: the schedule alone can take hours to start.

## 9. Report

Versions from → to; merged paths by group; the routed fork's removed files and how each reference was edited; each repair of `check` (field, value, reason); each conflict and how it was resolved; workflow changes; tests run, failed and skipped; whether the baseline moved; the commit `engine-update` marks; the `AUTOPILOT` state.

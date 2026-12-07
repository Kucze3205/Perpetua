#!/usr/bin/env bash
# One session. Started from $RUNNER_TEMP/trusted: the engine checkout is not on the disk while it runs.
# Input: $WORK/.session/ (put there by `loop.py stage-inputs`). Output: $WORK/.session/report.md, published by the epilogue.
# The agent has no `gh`, no push credentials and no GitHub token. An agent session runs on the CLI of its session provider
# (`session_provider.py`), staged here as provider.sh; its credential lives only in that CLI's process.
set -u
TRUSTED="$(cd "$(dirname "$0")" && pwd)"
OUT="${RUNNER_TEMP:-/tmp}"
cd "$WORK" || exit 1
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git checkout -q -B "task/$ISSUE"
date +%s > "$OUT/agent-start"

# Secrets: `resolve` only proves an approved name has a line in the pool, not that the repository secret has a value.
# `stage` writes the approved names (from the frozen consent) to $TRUSTED/secrets; an empty one stops the start before
# any agent code runs, and the epilogue turns the marker into `blocked: secret-missing:NAME`. Unapproved pool names
# need no unsetting here: the workflow expression already gives them empty.
while read -r name; do
  if [ -n "$name" ] && [ -z "${!name:-}" ]; then
    echo "$name" > "$OUT/secret-missing"
    echo 1 > "$OUT/agent-exit"
    date +%s > "$OUT/agent-end"
    exit 0
  fi
done < "$TRUSTED/secrets"

if [ "$KIND" = script ]; then
  # a deterministic role: no model, no credential
  unset CLAUDE_CODE_OAUTH_TOKEN GH_TOKEN GITHUB_TOKEN
  timeout "${AGENT_TIMEOUT}m" bash "$TRUSTED/command.sh" > "$OUT/script-output.txt" 2>&1
  echo $? > "$OUT/agent-exit"
  cat "$OUT/script-output.txt"
  date +%s > "$OUT/agent-end"
  exit 0
fi

# The provider's own word on the model, now that the agent has its credential and before it starts: a model it no longer
# has is not an agent error and nothing runs on another one in its place. A regular role's task ends here (the epilogue
# closes it `blocked`, `start:model-unavailable`); the Policymaker, the only one who can fix the alias, starts on the
# provider's default model and finds what is wrong in `.session/model-unavailable.json`.
# A provider that lists the models it has now (`provider.sh models`, asked in the credential step) is held to its list:
# a model outside it is unavailable without asking further. Without a list its `model` check decides.
if { [ -f "$OUT/provider-models" ] && ! grep -qxF -- "$MODEL" "$OUT/provider-models"; } \
   || [ "$(bash "$TRUSTED/provider.sh" model "$MODEL")" = unavailable ]; then
  echo "$MODEL" > "$OUT/model-unavailable"
  if [ "${ROLE:-}" != policymaker ]; then
    echo 1 > "$OUT/agent-exit"
    date +%s > "$OUT/agent-end"
    exit 0
  fi
  python3 -c 'import json, os; print(json.dumps({"alias": os.environ["ALIAS"], "provider": os.environ["PROVIDER"], "model": os.environ["MODEL"]}))' > .session/model-unavailable.json
  export MODEL="$FALLBACK_MODEL"
fi

export SESSION_END=$(( $(date +%s) + AGENT_TIMEOUT * 60 ))
unset GH_TOKEN GITHUB_TOKEN
bash "$TRUSTED/provider.sh" run
echo $? > "$OUT/agent-exit"
date +%s > "$OUT/agent-end"
exit 0

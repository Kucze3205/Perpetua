#!/usr/bin/env bash
# The shell half of the Claude session provider (`claude_provider.py`), staged as `provider.sh` on the session's machine.
#   install VERSION   install Claude Code
#   version           print its version
#   credential        print the HTTP status of the credential's probe
#   limit             the engine's own check of a usage limit: `true RESET`, `true` or `false`
#   model NAME        `unavailable` when Claude does not know the model (HTTP 404), else `available`
#   models            the model ids Claude has now, one per line; exit 1 and nothing printed when it gives no list
#   run               the whole session on `claude -p`; exits with the CLI's code
# The Claude credential lives only in the claude process and in the provider's own checks.
set -u
TRUSTED="$(cd "$(dirname "$0")" && pwd)"
OUT="${RUNNER_TEMP:-/tmp}"

case "${1:-}" in
  install) exec npm install -g "@anthropic-ai/claude-code@${2:?usage: provider.sh install VERSION}" ;;
  version) exec claude --version ;;
  credential|limit|model|models) exec python3 "$TRUSTED/claude_provider.py" "$@" ;;
  run) ;;
  *) echo "usage: provider.sh install VERSION | version | credential | limit | model NAME | models | run" >&2; exit 2 ;;
esac

AVAILABLE_TOOLS="$(cat "$TRUSTED/tools")"

# the end of a turn in -p is the end of the session: background work and Monitor die with the runner
export CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1
# API overload (429/529) is retried instead of ending the session; stream_filter.py ends it on a rejected limit event
export CLAUDE_CODE_RETRY_WATCHDOG=1
# long work in the foreground: by default Bash cuts off after 2 min
export BASH_DEFAULT_TIMEOUT_MS=$((AGENT_TIMEOUT * 60000)) BASH_MAX_TIMEOUT_MS=$((AGENT_TIMEOUT * 60000))
TOKEN="${CLAUDE_CODE_OAUTH_TOKEN:-}"
unset CLAUDE_CODE_OAUTH_TOKEN GH_TOKEN GITHUB_TOKEN

# the prompt goes through stdin: an argument over 128 KiB fails with E2BIG
CLAUDE_CODE_OAUTH_TOKEN="$TOKEN" timeout "${AGENT_TIMEOUT}m" claude -p \
  --model "$MODEL" --effort "$EFFORT" \
  --permission-mode acceptEdits --allowedTools "$TOOLS" --disallowedTools Monitor \
  --tools "$AVAILABLE_TOOLS" --strict-mcp-config --mcp-config "$TRUSTED/mcp.json" \
  --disable-slash-commands \
  --setting-sources '' --append-system-prompt-file "$TRUSTED/contract.md" \
  --settings "$TRUSTED/settings.json" \
  --max-turns "$MAX_TURNS" --output-format stream-json --verbose \
  < "$TRUSTED/prompt.md" 2> "$OUT/claude-stderr.txt" \
  | python3 "$TRUSTED/stream_filter.py" "$OUT"
exit "${PIPESTATUS[0]}"

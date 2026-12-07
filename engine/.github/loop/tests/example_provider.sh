#!/usr/bin/env bash
# The shell half of the test provider (`example_provider.py`), staged as `provider.sh`: the scripted "Example CLI" itself.
# `run` plays a short session on $WORK: one file written, the report, its timeline in Claude's stream shape through the
# engine's filter (live in the log, `stream.ndjson` for the artifact) and its result in `provider-result.json`.
# Its credential `EXAMPLE_TOKEN`: empty or `dead` is refused, `limited` has hit the usage limit, `nolist` cannot list its
# models (`models` fails), anything else is alive. Its list does not have `example-retired`, which `model` still accepts.
set -u
TRUSTED="$(cd "$(dirname "$0")" && pwd)"
OUT="${RUNNER_TEMP:-/tmp}"
TOKEN="${EXAMPLE_TOKEN:-}"

case "${1:-}" in
  install) exit 0 ;;
  version) echo "example-cli 1.0.0"; exit 0 ;;
  credential) case "$TOKEN" in ""|dead) echo 401 ;; *) echo 200 ;; esac; exit 0 ;;
  model) if [ "${2:-}" = example-gone ] && [ -n "$TOKEN" ]; then echo unavailable; else echo available; fi; exit 0 ;;
  models) if [ "$TOKEN" = nolist ]; then exit 1; fi; printf '%s\n' example-model-1 example-model-2 example-gone; exit 0 ;;
  limit) if [ "$TOKEN" = limited ]; then echo "true 2030-01-02T03:04:05Z"; else echo false; fi; exit 0 ;;
  run) ;;
  *) echo "usage: provider.sh install VERSION | version | credential | limit | models | model NAME | run" >&2; exit 2 ;;
esac

env | cut -d= -f1 > "$OUT/example-env"
cat "$TRUSTED/prompt.md" > "$OUT/example-prompt"
if [ "$TOKEN" = limited ]; then
  echo '{"limited": true, "error": "usage limit reached", "turns": 0}' > "$OUT/provider-result.json"
  exit 1
fi

mkdir -p src
echo "written by the Example CLI on $MODEL" > src/example.txt
printf '%s\n```yaml\nstatus: done\n```\nThe Example CLI wrote src/example.txt.\n' '<!-- session-report -->' > .session/report.md
python3 "$TRUSTED/stream_filter.py" "$OUT" <<EOF
{"type":"system","subtype":"init","cwd":"$PWD","model":"$MODEL"}
{"type":"assistant","timestamp":"2030-01-01T00:00:00Z","message":{"id":"m1","usage":{"input_tokens":40},"content":[{"type":"text","text":"Writing the file."},{"type":"tool_use","id":"t1","name":"Write","input":{"file_path":"$PWD/src/example.txt","content":"x"}}]}}
{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"ok"}]}}
{"type":"assistant","timestamp":"2030-01-01T00:00:05Z","message":{"id":"m2","usage":{"input_tokens":60},"content":[{"type":"text","text":"Done."}]}}
EOF
echo '{"turns": 2, "tokens": {"in": 100, "out": 20}}' > "$OUT/provider-result.json"
exit 0

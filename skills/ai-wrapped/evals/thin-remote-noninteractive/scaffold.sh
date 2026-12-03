#!/usr/bin/env bash
# Build the `solo-claude` fixture home in the run workspace (the current directory) and write aiw-env.sh.
set -eu
ROOT="${AIW_REPO:-$(cd "$(dirname "$0")/../../../.." && pwd)}"
if [ ! -f "$ROOT/dev/eval_scaffold.py" ]; then
  echo "dev/eval_scaffold.py not found under $ROOT: run from the ai-wrapped repo or set AIW_REPO" >&2
  exit 1
fi
exec python3 "$ROOT/dev/eval_scaffold.py" solo-claude --remote

#!/usr/bin/env bash
# Foreground on-demand launcher for Foundry Media Studio.
# Never installs a daemon or autostart service — runs only while this terminal is open (Ctrl+C to stop).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$REPO_DIR/.venv/bin/python"

if [[ ! -x "$PYTHON" ]]; then
  echo "Virtual environment not found at $REPO_DIR/.venv" >&2
  echo "Run: python3 -m venv .venv && .venv/bin/pip install -r src/requirements.txt edge-tts" >&2
  exit 1
fi

TRANSPORT="http"
EXTRA_ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--stdio" ]]; then
    TRANSPORT="stdio"
  else
    EXTRA_ARGS+=("$arg")
  fi
done

exec "$PYTHON" "$REPO_DIR/scripts/local_server.py" --transport "$TRANSPORT" "${EXTRA_ARGS[@]}"

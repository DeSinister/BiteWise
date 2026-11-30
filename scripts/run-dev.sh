#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
  echo "run-dev: sourced $ROOT/.env" >&2
else
  echo "run-dev: no $ROOT/.env — add CLAUDE_API_KEY and SECRET_KEY (see README.md)" >&2
fi

export PYTHONUNBUFFERED=1
exec python3 -u "$ROOT/app.py" "$@"
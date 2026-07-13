#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$SCRIPT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

if [[ -n "${BSR_PYTHON:-}" ]]; then
    PYTHON="$BSR_PYTHON"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON="$(command -v python3)"
elif [[ -x /usr/bin/python3 ]]; then
    PYTHON=/usr/bin/python3
else
    echo "blueStackRoot requires Python 3.9+; use the native dist/ build or install Python 3." >&2
    exit 1
fi

exec "$PYTHON" -m bluestacks_root.cli "$@"

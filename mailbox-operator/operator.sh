#!/bin/sh
# Runs the mailbox operator in the foreground with the kit's venv, or python3 if the kit has none. It installs,
# downloads and starts nothing by itself: the operator asks before any radio start. See README.md beside this file.
# Usage: sh mailbox-operator/operator.sh create|start|status|announce|stop /absolute/profile/path
kit=$(cd "$(dirname "$0")/.." && pwd) || exit 2
if [ -x "$kit/venv/bin/python" ]; then
    python="$kit/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    python=python3
else
    echo "Python 3.9 or later was not found. Install python3, python3-venv and python3-tk, then follow" \
        "mailbox-operator/README.md." >&2
    exit 2
fi
exec "$python" -IB "$kit/mailbox-operator/mailbox_operator.py" "$@"

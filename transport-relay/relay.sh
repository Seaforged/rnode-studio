#!/bin/sh
# Runs the Transport relay in the foreground with the kit's venv, or python3 if the kit has none. It installs,
# downloads and starts nothing by itself: start asks before Transport runs. See README.md beside this file.
# Usage: sh transport-relay/relay.sh create|check|start|status|stop /absolute/profile/path [MINUTES]
kit=$(cd "$(dirname "$0")/.." && pwd) || exit 2
if [ -x "$kit/venv/bin/python" ]; then
    python="$kit/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    python=python3
else
    echo "Python 3.9 or later was not found. Install python3 and python3-venv, then follow" \
        "transport-relay/README.md." >&2
    exit 2
fi
exec "$python" -IB "$kit/transport-relay/transport_relay.py" "$@"

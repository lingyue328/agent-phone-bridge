#!/bin/sh
set -eu

server="${XDG_DATA_HOME:-$HOME/.local/share}/agent-phone-bridge/venv/bin/agent-phone-mcp"
if [ ! -x "$server" ]; then
    printf '%s\n' 'Agent Phone Bridge is not installed for this user. Run scripts/install.sh from its checkout.' >&2
    exit 1
fi
exec "$server"

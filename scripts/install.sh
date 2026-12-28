#!/bin/sh
set -eu

case "${1:-simulator}" in
    simulator) extra='' ;;
    mac) extra='[mac]' ;;
    sip) extra='[sip]' ;;
    *)
        printf '%s\n' 'Usage: scripts/install.sh [simulator|mac|sip]' >&2
        exit 2
        ;;
esac
if [ "$#" -gt 1 ]; then
    printf '%s\n' 'Usage: scripts/install.sh [simulator|mac|sip]' >&2
    exit 2
fi

source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
runtime_dir="${XDG_DATA_HOME:-$HOME/.local/share}/agent-phone-bridge/venv"
python="${PHONE_BRIDGE_PYTHON:-python3.11}"

umask 077
"$python" -m venv "$runtime_dir"
"$runtime_dir/bin/python" -m pip install --upgrade pip setuptools
"$runtime_dir/bin/python" -m pip install "$source_dir$extra"

printf '%s\n' "Operator CLI: $runtime_dir/bin/agent-phone" "MCP server: $runtime_dir/bin/agent-phone-mcp"

#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AI_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PYTHON_BIN="${ROBIN_TELEGRAM_MCP_PYTHON:-$AI_ROOT/.venv-mail-mcp/bin/python}"
SERVER_SCRIPT="$SCRIPT_DIR/telegram_channel_mcp_server.py"

export ROBIN_AI_ROOT="${ROBIN_AI_ROOT:-$AI_ROOT}"

if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

exec "$PYTHON_BIN" "$SERVER_SCRIPT"

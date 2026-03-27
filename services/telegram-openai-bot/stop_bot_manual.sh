#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="${ROBIN_TELEGRAM_BOT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
INSTANCE="${1:-${ROBIN_TELEGRAM_BOT_INSTANCE:-primary}}"
BOT_PATTERN="${BASE_DIR}/.venv/bin/python -u ${BASE_DIR}/bot.py --instance ${INSTANCE}"

PIDS=$(pgrep -f "$BOT_PATTERN" || true)
if [[ -z "$PIDS" ]]; then
  echo "telegram bot is not running"
  exit 0
fi

echo "$PIDS" | xargs kill
echo "stopped telegram bot instance=$INSTANCE: $PIDS"

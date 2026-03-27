#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="${ROBIN_TELEGRAM_BOT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
AI_ROOT="${ROBIN_AI_ROOT:-$(cd "${BASE_DIR}/../.." && pwd)}"
INSTANCE="${1:-${ROBIN_TELEGRAM_BOT_INSTANCE:-primary}}"
ENV_FILE="${2:-${ROBIN_TELEGRAM_BOT_ENV_FILE:-${AI_ROOT}/local-secrets/telegram/bot-${INSTANCE}.env}}"
LOG_SUFFIX=""
if [[ "$INSTANCE" != "primary" ]]; then
  LOG_SUFFIX=".${INSTANCE}"
fi
LOG_FILE="${ROBIN_LOGS_ROOT:-${AI_ROOT}/logs}/telegram-codex-bot${LOG_SUFFIX}.manual.log"
BOT_PATTERN="${BASE_DIR}/.venv/bin/python -u ${BASE_DIR}/bot.py --instance ${INSTANCE}"

if pgrep -f "$BOT_PATTERN" >/dev/null 2>&1; then
  echo "telegram bot is already running"
  pgrep -af "$BOT_PATTERN" || true
  exit 0
fi

cd "$BASE_DIR"
mkdir -p "$(dirname "$LOG_FILE")"
nohup "$BASE_DIR/.venv/bin/python" -u "$BASE_DIR/bot.py" --instance "$INSTANCE" --env-file "$ENV_FILE" >> "$LOG_FILE" 2>&1 &
PID=$!
echo "started telegram bot: pid=$PID instance=$INSTANCE"
echo "env: $ENV_FILE"
echo "log: $LOG_FILE"

#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AI_ROOT="${ROBIN_AI_ROOT:-$(cd "${BASE_DIR}/../.." && pwd)}"
INSTANCE="${ROBIN_TELEGRAM_BOT_INSTANCE:-primary}"
ENV_FILE="${ROBIN_TELEGRAM_BOT_ENV_FILE:-${AI_ROOT}/local-secrets/telegram/bot-${INSTANCE}.env}"
export HOME="${HOME:-$(eval echo "~$(whoami)")}"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"

cd "$BASE_DIR"

mkdir -p "${AI_ROOT}/logs"
exec "$BASE_DIR/.venv/bin/python" "$BASE_DIR/bot.py" --instance "$INSTANCE" --env-file "$ENV_FILE"

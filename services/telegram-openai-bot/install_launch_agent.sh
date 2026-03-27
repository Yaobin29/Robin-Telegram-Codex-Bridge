#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="${ROBIN_TELEGRAM_BOT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
AI_ROOT="${ROBIN_AI_ROOT:-$(cd "${BASE_DIR}/../.." && pwd)}"
INSTANCE="${1:-${ROBIN_TELEGRAM_BOT_INSTANCE:-primary}}"
ENV_FILE="${2:-${ROBIN_TELEGRAM_BOT_ENV_FILE:-${AI_ROOT}/local-secrets/telegram/bot-${INSTANCE}.env}}"
PLIST_SRC="${BASE_DIR}/launchd/com.wyb.telegram-codex-bot.plist"
LABEL="com.wyb.telegram-codex-bot"
if [[ "$INSTANCE" != "primary" ]]; then
  LABEL="${LABEL}.${INSTANCE}"
fi
PLIST_DST="$HOME/Library/LaunchAgents/${LABEL}.plist"
STDOUT_LOG="${AI_ROOT}/logs/telegram-codex-bot"
STDERR_LOG="${AI_ROOT}/logs/telegram-codex-bot"
if [[ "$INSTANCE" != "primary" ]]; then
  STDOUT_LOG="${STDOUT_LOG}.${INSTANCE}"
  STDERR_LOG="${STDERR_LOG}.${INSTANCE}"
fi
STDOUT_LOG="${STDOUT_LOG}.stdout.log"
STDERR_LOG="${STDERR_LOG}.stderr.log"

mkdir -p "$HOME/Library/LaunchAgents"
mkdir -p "${AI_ROOT}/logs"
sed \
  -e "s#__BASE_DIR__#${BASE_DIR//\#/\\#}#g" \
  -e "s#__AI_ROOT__#${AI_ROOT//\#/\\#}#g" \
  -e "s#__HOME__#${HOME//\#/\\#}#g" \
  -e "s#__LABEL__#${LABEL//\#/\\#}#g" \
  -e "s#__INSTANCE__#${INSTANCE//\#/\\#}#g" \
  -e "s#__ENV_FILE__#${ENV_FILE//\#/\\#}#g" \
  -e "s#__STDOUT_LOG__#${STDOUT_LOG//\#/\\#}#g" \
  -e "s#__STDERR_LOG__#${STDERR_LOG//\#/\\#}#g" \
  "$PLIST_SRC" > "$PLIST_DST"

chmod +x "$BASE_DIR/run_launchd.sh"

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST_DST"
launchctl enable "gui/$(id -u)/$LABEL"
launchctl kickstart -k "gui/$(id -u)/$LABEL"

echo "Installed and started: $LABEL"
echo "instance: $INSTANCE"
echo "env: $ENV_FILE"
echo "plist: $PLIST_DST"

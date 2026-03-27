#!/usr/bin/env bash
set -euo pipefail

INSTANCE="${1:-${ROBIN_TELEGRAM_BOT_INSTANCE:-primary}}"
LABEL="com.wyb.telegram-codex-bot"
if [[ "$INSTANCE" != "primary" ]]; then
  LABEL="${LABEL}.${INSTANCE}"
fi
PLIST_DST="$HOME/Library/LaunchAgents/${LABEL}.plist"

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
launchctl disable "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$PLIST_DST"

echo "Uninstalled: $LABEL"

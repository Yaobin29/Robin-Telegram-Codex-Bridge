#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AI_ROOT="${ROBIN_AI_ROOT:-$(cd "${BASE_DIR}/../.." && pwd)}"
PLIST_DST="$HOME/Library/LaunchAgents/com.wyb.telegram-toggle-watcher.plist"
LABEL="com.wyb.telegram-toggle-watcher"

mkdir -p "$HOME/Library/LaunchAgents"
mkdir -p "${AI_ROOT}/logs"

cat > "$PLIST_DST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${BASE_DIR}/run_launchd.sh</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>WorkingDirectory</key>
  <string>${BASE_DIR}</string>
  <key>StandardOutPath</key>
  <string>${AI_ROOT}/logs/telegram-toggle-watcher.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>${AI_ROOT}/logs/telegram-toggle-watcher.stderr.log</string>
</dict>
</plist>
PLIST

chmod +x "${BASE_DIR}/run_launchd.sh"
launchctl bootout "gui/$(id -u)/${LABEL}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST_DST"
launchctl enable "gui/$(id -u)/${LABEL}"
launchctl kickstart -k "gui/$(id -u)/${LABEL}"

echo "Installed and started: ${LABEL}"

#!/usr/bin/env bash
set -euo pipefail

COMMAND="${1:-status}"
TAIL_LINES="${TAIL_LINES:-40}"
LAUNCH_LABEL="com.wyb.telegram-codex-bot"

find_ai_root() {
  if [[ -n "${ROBIN_AI_ROOT:-}" ]] && [[ -f "${ROBIN_AI_ROOT}/06-services/telegram-openai-bot/bot.py" ]]; then
    printf '%s\n' "${ROBIN_AI_ROOT}"
    return 0
  fi

  local dir="${PWD}"
  while [[ "$dir" != "/" ]]; do
    if [[ -f "$dir/06-services/telegram-openai-bot/bot.py" ]]; then
      printf '%s\n' "$dir"
      return 0
    fi
    dir="$(dirname "$dir")"
  done

  return 1
}

AI_ROOT="$(find_ai_root || true)"
if [[ -z "$AI_ROOT" ]]; then
  echo "ERROR: Could not locate Robin AI root from current workspace."
  echo "Hint: run this from a Robin_AIagent workspace or export ROBIN_AI_ROOT."
  exit 2
fi

SERVICE_ROOT="${AI_ROOT}/06-services/telegram-openai-bot"
BOT_FILE="${SERVICE_ROOT}/bot.py"
PYTHON_BIN="${SERVICE_ROOT}/.venv/bin/python"
ENV_FILE="${SERVICE_ROOT}/.env"
REQUIREMENTS_FILE="${SERVICE_ROOT}/requirements.txt"
INSTALL_SCRIPT="${SERVICE_ROOT}/install_launch_agent.sh"
UNINSTALL_SCRIPT="${SERVICE_ROOT}/uninstall_launch_agent.sh"
LOG_ROOT="${ROBIN_LOGS_ROOT:-${AI_ROOT}/logs}"
MANUAL_LOG="${LOG_ROOT}/telegram-codex-bot.manual.log"
FALLBACK_ERR_LOG="${LOG_ROOT}/telegram-codex-bot.stderr.log"
PID_FILE="${LOG_ROOT}/telegram-codex-bot.manual.pid"

mkdir -p "$LOG_ROOT"

running_pid() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
      printf '%s\n' "$pid"
      return 0
    fi
    rm -f "$PID_FILE"
  fi

  local found
  found="$(ps -eo pid=,command= | awk -v root="$SERVICE_ROOT" '$0 ~ root && $0 ~ /bot\.py/ {print $1; exit}')"
  if [[ -n "$found" ]]; then
    printf '%s\n' "$found" > "$PID_FILE"
    printf '%s\n' "$found"
    return 0
  fi
  return 1
}

launchd_loaded() {
  launchctl list | grep -q "$LAUNCH_LABEL"
}

status_cmd() {
  echo "AI_ROOT=$AI_ROOT"
  echo "SERVICE_ROOT=$SERVICE_ROOT"
  echo "ENV_FILE_PRESENT=$([[ -f "$ENV_FILE" ]] && echo yes || echo no)"
  echo "PYTHON_PRESENT=$([[ -x "$PYTHON_BIN" ]] && echo yes || echo no)"

  if pid="$(running_pid)"; then
    echo "MANUAL_STATUS=running"
    echo "PID=$pid"
  else
    echo "MANUAL_STATUS=stopped"
  fi

  if launchd_loaded; then
    echo "LAUNCHD_STATUS=loaded"
    launchctl list | grep "$LAUNCH_LABEL" || true
  else
    echo "LAUNCHD_STATUS=not-loaded"
  fi
}

setup_cmd() {
  local failed=0
  echo "[CHECK] service_root: $([[ -f "$BOT_FILE" ]] && echo ok || echo missing)"
  [[ -f "$BOT_FILE" ]] || failed=1
  echo "[CHECK] .env: $([[ -f "$ENV_FILE" ]] && echo ok || echo missing)"
  [[ -f "$ENV_FILE" ]] || failed=1
  echo "[CHECK] venv python: $([[ -x "$PYTHON_BIN" ]] && echo ok || echo missing)"
  [[ -x "$PYTHON_BIN" ]] || failed=1
  echo "[CHECK] requirements.txt: $([[ -f "$REQUIREMENTS_FILE" ]] && echo ok || echo missing)"
  [[ -f "$REQUIREMENTS_FILE" ]] || failed=1

  if [[ -x "$PYTHON_BIN" ]]; then
    if "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1
import telegram, requests, dotenv
print("ok")
PY
    then
      echo "[CHECK] python deps: ok"
    else
      echo "[CHECK] python deps: missing"
      failed=1
    fi
  fi

  if [[ "$failed" -ne 0 ]]; then
    echo "SETUP_STATUS=needs-fix"
    echo "Fix the missing items first, then run: bash $0 on"
    exit 1
  fi

  echo "SETUP_STATUS=ready"
}

on_cmd() {
  setup_cmd >/dev/null
  if pid="$(running_pid)"; then
    echo "Telegram channel already running. pid=$pid"
    exit 0
  fi

  nohup "$PYTHON_BIN" -u "$BOT_FILE" >> "$MANUAL_LOG" 2>&1 < /dev/null &
  local pid=$!
  echo "$pid" > "$PID_FILE"
  sleep 2

  if ps -p "$pid" >/dev/null 2>&1; then
    echo "Telegram channel started. pid=$pid"
    echo "log=$MANUAL_LOG"
    exit 0
  fi

  rm -f "$PID_FILE"
  echo "ERROR: Telegram channel failed to start."
  [[ -f "$MANUAL_LOG" ]] && tail -n "$TAIL_LINES" "$MANUAL_LOG"
  exit 1
}

off_cmd() {
  local pid=""
  pid="$(running_pid || true)"
  if [[ -z "$pid" ]]; then
    rm -f "$PID_FILE"
    echo "Telegram channel already stopped."
    exit 0
  fi

  kill "$pid" >/dev/null 2>&1 || true
  for _ in 1 2 3 4 5; do
    if ! ps -p "$pid" >/dev/null 2>&1; then
      rm -f "$PID_FILE"
      echo "Telegram channel stopped. pid=$pid"
      exit 0
    fi
    sleep 1
  done

  kill -9 "$pid" >/dev/null 2>&1 || true
  rm -f "$PID_FILE"
  echo "Telegram channel force-stopped. pid=$pid"
}

restart_cmd() {
  off_cmd || true
  on_cmd
}

logs_cmd() {
  if [[ -f "$MANUAL_LOG" ]]; then
    tail -n "$TAIL_LINES" "$MANUAL_LOG"
    exit 0
  fi
  if [[ -f "$FALLBACK_ERR_LOG" ]]; then
    tail -n "$TAIL_LINES" "$FALLBACK_ERR_LOG"
    exit 0
  fi
  echo "No Telegram log file found."
}

auto_on_cmd() {
  if [[ ! -x "$INSTALL_SCRIPT" ]]; then
    echo "ERROR: launchd install script not found: $INSTALL_SCRIPT"
    exit 1
  fi
  "$INSTALL_SCRIPT"
}

auto_off_cmd() {
  if [[ -x "$UNINSTALL_SCRIPT" ]]; then
    "$UNINSTALL_SCRIPT"
    exit 0
  fi

  launchctl bootout "gui/$(id -u)/$LAUNCH_LABEL" >/dev/null 2>&1 || true
  rm -f "$HOME/Library/LaunchAgents/${LAUNCH_LABEL}.plist"
  echo "LaunchAgent removed: $LAUNCH_LABEL"
}

case "$COMMAND" in
  status) status_cmd ;;
  setup) setup_cmd ;;
  on) on_cmd ;;
  off) off_cmd ;;
  restart) restart_cmd ;;
  logs) logs_cmd ;;
  auto-on) auto_on_cmd ;;
  auto-off) auto_off_cmd ;;
  *)
    echo "Usage: bash $0 {status|setup|on|off|restart|logs|auto-on|auto-off}"
    exit 2
    ;;
esac

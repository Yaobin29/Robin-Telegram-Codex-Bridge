#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AI_ROOT="${ROBIN_AI_ROOT:-$(cd "${BASE_DIR}/../.." && pwd)}"

export ROBIN_AI_ROOT="${AI_ROOT}"
exec /usr/bin/python3 "${BASE_DIR}/telegram_toggle_watcher.py"

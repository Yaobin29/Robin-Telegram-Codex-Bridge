#!/usr/bin/env python3
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(os.getenv("ROBIN_AI_ROOT", Path(__file__).resolve().parents[2])).expanduser()
CODEX_CONFIG = Path(os.getenv("CODEX_CONFIG_FILE", str(Path.home() / ".codex" / "config.toml"))).expanduser()
BOT_ROOT = Path(
    os.getenv(
        "ROBIN_TELEGRAM_RUNTIME_ROOT",
        str(ROOT / "06-services" / "telegram-openai-bot"),
    )
).expanduser()
BOT_FILE = BOT_ROOT / "bot.py"
BOT_PYTHON = BOT_ROOT / ".venv" / "bin" / "python"
LOG_ROOT = Path(os.getenv("ROBIN_LOGS_ROOT", str(ROOT / "logs"))).expanduser()
WATCHER_LOG = LOG_ROOT / "telegram-toggle-watcher.log"

POLL_SECONDS = 3


class TelegramWatcher:
    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.stopping = False

    def desired_enabled(self) -> bool:
        if not CODEX_CONFIG.exists():
            return False
        data = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))
        section = (data.get("mcp_servers") or {}).get("telegram_channel") or {}
        enabled = section.get("enabled")
        return enabled is not False

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start_bot(self) -> None:
        if self.is_running():
            return
        LOG_ROOT.mkdir(parents=True, exist_ok=True)
        with WATCHER_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} start requested\n")
        log_handle = (LOG_ROOT / "telegram-codex-bot.watcher-managed.log").open("a", encoding="utf-8")
        env = os.environ.copy()
        env.setdefault("ROBIN_AI_ROOT", str(ROOT))
        self.proc = subprocess.Popen(
            [str(BOT_PYTHON), "-u", str(BOT_FILE)],
            cwd=str(BOT_ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            start_new_session=True,
        )

    def stop_bot(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=3)
        with WATCHER_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} stop requested\n")

    def tick(self) -> None:
        enabled = self.desired_enabled()
        if enabled:
            self.start_bot()
        else:
            self.stop_bot()

    def shutdown(self, *_: object) -> None:
        self.stopping = True
        self.stop_bot()
        raise SystemExit(0)

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.shutdown)
        signal.signal(signal.SIGINT, self.shutdown)
        while not self.stopping:
            self.tick()
            time.sleep(POLL_SECONDS)


def main() -> int:
    if not BOT_PYTHON.exists() or not BOT_FILE.exists():
        print("telegram watcher prerequisites missing", file=sys.stderr)
        return 1
    watcher = TelegramWatcher()
    watcher.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

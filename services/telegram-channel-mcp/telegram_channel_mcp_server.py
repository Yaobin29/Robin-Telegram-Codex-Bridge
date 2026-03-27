#!/usr/bin/env python3
from __future__ import annotations

import atexit
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

APP_NAME = "telegram_channel"


def _resolve_ai_root() -> Path:
    env_root = os.getenv("ROBIN_AI_ROOT")
    if env_root:
        return Path(env_root).expanduser()

    cwd = Path.cwd().expanduser()
    if cwd.name == "Robin_AIagent":
        return cwd

    nested = cwd / "Robin_AIagent"
    if nested.exists():
        return nested

    return cwd


ROOT = _resolve_ai_root()

CONTROL_SH = Path(
    os.getenv(
        "ROBIN_TELEGRAM_CHANNEL_SH",
        str(ROOT / "scripts" / "telegram_channel.sh"),
    )
).expanduser()

mcp = FastMCP(APP_NAME)
BOT_ROOT = ROOT / "06-services" / "telegram-openai-bot"
BOT_FILE = BOT_ROOT / "bot.py"
BOT_PYTHON = BOT_ROOT / ".venv" / "bin" / "python"
if str(BOT_ROOT) not in sys.path:
    sys.path.insert(0, str(BOT_ROOT))

import telegram_capabilities as telegram_caps

LOG_ROOT = Path(os.getenv("ROBIN_LOGS_ROOT", str(ROOT / "logs"))).expanduser()
MANAGED_LOG = LOG_ROOT / "telegram-codex-bot.mcp.log"
OWNER_LOCK = LOG_ROOT / "telegram-codex-bot.mcp.owner"
CODEX_CONFIG = Path(os.getenv("CODEX_CONFIG_FILE", str(Path.home() / ".codex" / "config.toml"))).expanduser()
WATCHER_LABEL = "com.wyb.telegram-toggle-watcher"
WATCHER_ROOT = Path(
    os.getenv("ROBIN_TELEGRAM_WATCHER_ROOT", str(ROOT / "services" / "telegram-toggle-watcher"))
).expanduser()
WATCHER_LOG_ROOT = WATCHER_ROOT / "logs"
WATCHER_STDOUT = WATCHER_LOG_ROOT / "telegram-toggle-watcher.stdout.log"
WATCHER_STDERR = WATCHER_LOG_ROOT / "telegram-toggle-watcher.stderr.log"
WATCHER_ACTIVITY_LOG = WATCHER_LOG_ROOT / "telegram-toggle-watcher.log"
MANAGED_RUNTIME_ROOT = Path(
    os.getenv("ROBIN_TELEGRAM_MANAGED_RUNTIME_ROOT", str(BOT_ROOT))
).expanduser()
MANAGED_BOT_PYTHON = MANAGED_RUNTIME_ROOT / ".venv" / "bin" / "python"
MANAGED_BOT_FILE = MANAGED_RUNTIME_ROOT / "bot.py"
MANAGED_BOT_LOG = MANAGED_RUNTIME_ROOT / "logs" / "telegram-codex-bot.watcher-managed.log"


class TelegramBotManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._desired_running = True
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._monitor = threading.Thread(target=self._watchdog_loop, daemon=True)
        self._owner = False

    def start(self) -> None:
        LOG_ROOT.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._desired_running = True
            self._acquire_owner_lock_locked()
            self._ensure_running_locked()
        if not self._monitor.is_alive():
            self._monitor.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._desired_running = False
            self._stop_locked()
            self._release_owner_lock_locked()

    def turn_on(self) -> dict[str, Any]:
        with self._lock:
            self._desired_running = True
            self._acquire_owner_lock_locked()
            self._ensure_running_locked()
            return self.snapshot_locked()

    def turn_off(self) -> dict[str, Any]:
        with self._lock:
            self._desired_running = False
            self._stop_locked()
            return self.snapshot_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self.snapshot_locked()

    def _watchdog_loop(self) -> None:
        while not self._stop_event.wait(3):
            with self._lock:
                if self._desired_running:
                    self._acquire_owner_lock_locked()
                    self._ensure_running_locked()

    def _is_alive_locked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_running_locked(self) -> None:
        if not self._owner:
            return
        if self._is_alive_locked():
            return
        if self._proc is not None and self._proc.poll() is not None:
            self._proc = None
        self._start_locked()

    def _start_locked(self) -> None:
        if not BOT_PYTHON.exists():
            raise RuntimeError(f"Telegram bot Python not found: {BOT_PYTHON}")
        if not BOT_FILE.exists():
            raise RuntimeError(f"Telegram bot file not found: {BOT_FILE}")

        log_handle = MANAGED_LOG.open("a", encoding="utf-8")
        env = os.environ.copy()
        env.setdefault("ROBIN_AI_ROOT", str(ROOT))

        # Use absolute paths so status checks can reliably find the managed process.
        self._proc = subprocess.Popen(
            [str(BOT_PYTHON), "-u", str(BOT_FILE)],
            cwd=str(BOT_ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            start_new_session=True,
        )
        time.sleep(1.5)
        if self._proc.poll() is not None:
            raise RuntimeError(
                f"Telegram bot exited immediately with code {self._proc.returncode}. Check log: {MANAGED_LOG}"
            )

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=3)

    def _pid_is_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _acquire_owner_lock_locked(self) -> None:
        if self._owner:
            return
        LOG_ROOT.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                fd = os.open(str(OWNER_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(str(os.getpid()))
                self._owner = True
                return
            except FileExistsError:
                try:
                    owner_pid = int(OWNER_LOCK.read_text(encoding="utf-8").strip() or "0")
                except (OSError, ValueError):
                    owner_pid = 0
                if owner_pid and self._pid_is_alive(owner_pid):
                    self._owner = owner_pid == os.getpid()
                    return
                try:
                    OWNER_LOCK.unlink()
                except FileNotFoundError:
                    pass

    def _release_owner_lock_locked(self) -> None:
        if not self._owner:
            return
        try:
            OWNER_LOCK.unlink()
        except FileNotFoundError:
            pass
        self._owner = False

    def snapshot_locked(self) -> dict[str, Any]:
        alive = self._is_alive_locked()
        proc = self._proc
        return {
            "managed_by_mcp": True,
            "mcp_instance_pid": os.getpid(),
            "is_primary_owner": self._owner,
            "desired_running": self._desired_running,
            "bot_running": alive,
            "pid": proc.pid if alive and proc else None,
            "log_file": str(MANAGED_LOG),
            "owner_lock": str(OWNER_LOCK),
        }


BOT_MANAGER = TelegramBotManager()


def _run_control(command: str, tail_lines: int = 60) -> subprocess.CompletedProcess[str]:
    if not CONTROL_SH.exists():
        raise RuntimeError(f"Telegram control script not found: {CONTROL_SH}")

    env = os.environ.copy()
    env.setdefault("ROBIN_AI_ROOT", str(ROOT))
    env["TAIL_LINES"] = str(max(1, tail_lines))

    proc = subprocess.run(
        ["/bin/bash", str(CONTROL_SH), command],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
    )
    return proc


def _parse_key_value_output(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "=" in line and not line.startswith("-"):
            key, value = line.split("=", 1)
            data[key.strip().lower()] = value.strip()
        else:
            lines.append(line)
    if lines:
        data["messages"] = lines
    return data


def _result(command: str, proc: subprocess.CompletedProcess[str], tail_lines: int = 60) -> dict[str, Any]:
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    payload = {
        "command": command,
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "tail_lines": tail_lines,
    }
    payload.update(_parse_key_value_output(stdout))
    return payload


def _with_manager_state(payload: dict[str, Any]) -> dict[str, Any]:
    payload.update(BOT_MANAGER.snapshot())
    return payload


def _tail_text(path: Path, max_chars: int = 2000) -> str:
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8")[-max_chars:]
    except OSError:
        return ""


def _settings_state() -> dict[str, Any]:
    enabled = None
    parse_error = ""
    if CODEX_CONFIG.exists():
        try:
            config = tomllib.loads(CODEX_CONFIG.read_text(encoding="utf-8"))
            section = (config.get("mcp_servers") or {}).get("telegram_channel") or {}
            enabled = section.get("enabled")
        except Exception as exc:
            parse_error = str(exc)
    effective_enabled = enabled is not False
    return {
        "config_path": str(CODEX_CONFIG),
        "telegram_channel_enabled_raw": enabled,
        "telegram_channel_enabled_effective": effective_enabled,
        "config_parse_error": parse_error,
    }


def _watcher_state() -> dict[str, Any]:
    proc = subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{WATCHER_LABEL}"],
        capture_output=True,
        text=True,
    )
    running = False
    pid = None
    details = (proc.stdout or "").strip()
    if proc.returncode == 0:
        for line in details.splitlines():
            stripped = line.strip()
            if stripped in {"state = running", "state = waiting"}:
                running = stripped == "state = running"
            if stripped.startswith("pid = "):
                try:
                    pid = int(stripped.split("=", 1)[1].strip())
                except ValueError:
                    pid = None
    return {
        "watcher_label": WATCHER_LABEL,
        "watcher_registered": proc.returncode == 0,
        "watcher_running": running,
        "watcher_pid": pid,
        "watcher_launchctl_exit": proc.returncode,
        "watcher_launchctl_output": details or (proc.stderr or "").strip(),
        "watcher_stdout_path": str(WATCHER_STDOUT),
        "watcher_stderr_path": str(WATCHER_STDERR),
        "watcher_activity_log_path": str(WATCHER_ACTIVITY_LOG),
        "watcher_stdout_tail": _tail_text(WATCHER_STDOUT),
        "watcher_stderr_tail": _tail_text(WATCHER_STDERR),
        "watcher_activity_tail": _tail_text(WATCHER_ACTIVITY_LOG),
    }


def _bot_state() -> dict[str, Any]:
    proc = subprocess.run(
        ["pgrep", "-af", f"{MANAGED_BOT_PYTHON} -u {MANAGED_BOT_FILE}"],
        capture_output=True,
        text=True,
    )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    pids: list[int] = []
    for line in lines:
        parts = line.split(maxsplit=1)
        if not parts:
            continue
        try:
            pids.append(int(parts[0]))
        except ValueError:
            continue
    return {
        "bot_runtime_root": str(MANAGED_RUNTIME_ROOT),
        "bot_python_path": str(MANAGED_BOT_PYTHON),
        "bot_file_path": str(MANAGED_BOT_FILE),
        "bot_online": bool(pids),
        "bot_pid": pids[0] if pids else None,
        "bot_pid_count": len(pids),
        "bot_process_lines": lines,
        "bot_log_path": str(MANAGED_BOT_LOG),
        "bot_log_tail": _tail_text(MANAGED_BOT_LOG),
    }


def _compose_status() -> dict[str, Any]:
    settings = _settings_state()
    watcher = _watcher_state()
    bot = _bot_state()
    summary = {
        "settings_switch_on": settings["telegram_channel_enabled_effective"],
        "watcher_online": watcher["watcher_running"],
        "telegram_online": bot["bot_online"],
    }
    summary["healthy"] = all(summary.values())
    return {
        "summary": summary,
        "settings": settings,
        "watcher": watcher,
        "bot": bot,
    }


@mcp.tool()
def telegram_channel_health() -> dict[str, Any]:
    """Check whether the local Telegram channel controller is present and the bot config looks ready."""
    proc = _run_control("status")
    status = _with_manager_state(_result("status", proc))
    status["controller_exists"] = CONTROL_SH.exists()
    status["controller_path"] = str(CONTROL_SH)
    status["bot_root"] = str(BOT_ROOT)
    status["bot_python_exists"] = BOT_PYTHON.exists()
    status["bot_file_exists"] = BOT_FILE.exists()
    status["triage"] = _compose_status()
    return status


@mcp.tool()
def telegram_channel_status() -> dict[str, Any]:
    """Get current local Telegram relay status, including manual and launchd state."""
    payload = _with_manager_state(_result("status", _run_control("status")))
    payload["triage"] = _compose_status()
    return payload


@mcp.tool()
def telegram_channel_on() -> dict[str, Any]:
    """Start the local Telegram relay bot in manual mode."""
    return _with_manager_state(BOT_MANAGER.turn_on())


@mcp.tool()
def telegram_channel_off() -> dict[str, Any]:
    """Stop the local Telegram relay bot in manual mode."""
    return _with_manager_state(BOT_MANAGER.turn_off())


@mcp.tool()
def telegram_channel_restart() -> dict[str, Any]:
    """Restart the local Telegram relay bot in manual mode."""
    BOT_MANAGER.turn_off()
    return _with_manager_state(BOT_MANAGER.turn_on())


@mcp.tool()
def telegram_send_message(chat_id: int, text: str, parse_mode: str = "", instance_slug: str = "primary") -> dict[str, Any]:
    """Send a Telegram message through the configured local bot instance."""
    payload = telegram_caps.send_telegram_message(
        chat_id=chat_id,
        text=text,
        parse_mode=parse_mode or None,
        instance_slug=instance_slug,
        ai_root=ROOT,
    )
    return _with_manager_state(payload)


@mcp.tool()
def telegram_get_chat_binding(chat_id: int, instance_slug: str = "primary") -> dict[str, Any]:
    """Read the persisted Telegram chat to Codex thread binding for one bot instance."""
    payload = telegram_caps.get_chat_binding(chat_id=chat_id, instance_slug=instance_slug, ai_root=ROOT)
    return _with_manager_state(payload)


@mcp.tool()
def telegram_set_chat_binding(chat_id: int, thread_id: str, instance_slug: str = "primary") -> dict[str, Any]:
    """Persist the Telegram chat to Codex thread binding for one bot instance."""
    payload = telegram_caps.set_chat_binding(
        chat_id=chat_id,
        thread_id=thread_id,
        instance_slug=instance_slug,
        ai_root=ROOT,
    )
    return _with_manager_state(payload)


@mcp.tool()
def telegram_clip_url_to_obsidian(
    chat_id: int,
    user_id: int,
    text: str,
    url: str = "",
    tags: str = "",
    reply_mode: str = "",
    instance_slug: str = "primary",
) -> dict[str, Any]:
    """Clip one Telegram URL into Obsidian Clippings through the shared Telegram capability layer."""
    payload = telegram_caps.clip_url_to_obsidian(
        chat_id=chat_id,
        user_id=user_id,
        text=text,
        url=url or None,
        tags=[item.strip() for item in tags.split(",") if item.strip()] or None,
        reply_mode=reply_mode or None,
        instance_slug=instance_slug,
        ai_root=ROOT,
    )
    return _with_manager_state(payload)


@mcp.tool()
def telegram_route_to_codex(
    chat_id: int,
    user_id: int,
    text: str,
    mode: str = "",
    image_paths: list[str] | None = None,
    instance_slug: str = "primary",
) -> dict[str, Any]:
    """Route one Telegram request into Codex with binding, mode selection, and visibility sync handled centrally."""
    payload = telegram_caps.route_to_codex(
        chat_id=chat_id,
        user_id=user_id,
        text=text,
        mode=mode or None,
        image_paths=image_paths,
        instance_slug=instance_slug,
        ai_root=ROOT,
    )
    return _with_manager_state(payload)


@mcp.tool()
def telegram_route_to_task(chat_id: int, text: str, instance_slug: str = "primary", skip_dida_refresh: bool = False) -> dict[str, Any]:
    """Route one Telegram quick task action or task query through Linear Work OS from the Telegram plugin layer."""
    payload = telegram_caps.route_to_task(
        chat_id=chat_id,
        text=text,
        instance_slug=instance_slug,
        ai_root=ROOT,
        skip_dida_refresh=skip_dida_refresh,
    )
    return _with_manager_state(payload)


@mcp.tool()
def telegram_channel_logs(tail_lines: int = 60) -> dict[str, Any]:
    """Read recent Telegram relay log output."""
    payload = _result("logs", _run_control("logs", tail_lines=tail_lines), tail_lines=tail_lines)
    if MANAGED_LOG.exists():
        payload["managed_log_tail"] = MANAGED_LOG.read_text(encoding="utf-8")[-4000:]
    return _with_manager_state(payload)


@mcp.tool()
def telegram_channel_setup() -> dict[str, Any]:
    """Validate local Telegram relay prerequisites such as .env, venv, and Python deps."""
    return _result("setup", _run_control("setup"))


@mcp.tool()
def telegram_channel_auto_on() -> dict[str, Any]:
    """Enable launchd auto-start for the Telegram relay bot."""
    return _result("auto-on", _run_control("auto-on"))


@mcp.tool()
def telegram_channel_auto_off() -> dict[str, Any]:
    """Disable launchd auto-start for the Telegram relay bot."""
    return _result("auto-off", _run_control("auto-off"))


def _handle_shutdown(*_: Any) -> None:
    BOT_MANAGER.shutdown()


if __name__ == "__main__":
    atexit.register(_handle_shutdown)
    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)
    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower() or "stdio"
    if transport != "stdio":
        mcp.settings.host = os.getenv("MCP_HOST", mcp.settings.host)
        mcp.settings.port = int(os.getenv("MCP_PORT", "3326"))
        mcp.settings.streamable_http_path = os.getenv("MCP_PATH", mcp.settings.streamable_http_path)
        mcp.settings.sse_path = os.getenv("MCP_SSE_PATH", mcp.settings.sse_path)
    mcp.run(transport=transport)

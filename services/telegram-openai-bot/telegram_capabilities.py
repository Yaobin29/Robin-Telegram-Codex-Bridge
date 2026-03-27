#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values

SERVICE_ROOT = Path(__file__).resolve().parent
DEFAULT_AI_ROOT = SERVICE_ROOT.parents[1]
DEFAULT_OBSIDIAN_VAULT = "Robin_AIagent"
DEFAULT_OBSIDIAN_CLIPPINGS_DIR = "Clippings"
DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_DELAY_SECONDS = 6.0
DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_RETRY_COUNT = 2
DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_RETRY_DELAY_SECONDS = 4.0
DEFAULT_OBSIDIAN_CLIP_MIN_BODY_CHARS = 280
DEFAULT_OBSIDIAN_WEBVIEWER_PRIME_ENABLED = True
DEFAULT_TELEGRAM_API_BASE = "https://api.telegram.org"
DEFAULT_SEND_TIMEOUT_SECONDS = 30
DEFAULT_CODEX_TIMEOUT_SECONDS = 420
CLIP_REQUEST_KEYWORDS = (
    "clip",
    "clipping",
    "剪藏",
    "剪辑到",
    "保存到仓库",
    "保存到库",
    "保存到clippings",
    "保存到 clipping",
    "保存到 clipping 文件夹",
    "保存到 clippings 文件夹",
    "存到clippings",
    "存到 clipping",
    "学习一下",
    "学一下",
)
CLIP_TAG_PREFIX = "clip/"
URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+")


@dataclass(frozen=True)
class TelegramRuntimeContext:
    instance_slug: str
    ai_root: Path
    local_secrets_root: Path
    env_file: Path
    chat_session_file: Path
    output_root: Path
    env: dict[str, str]

    @property
    def codex_home(self) -> Path:
        return Path(self.env.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser()

    @property
    def codex_state_db(self) -> Path:
        return self.codex_home / "state_5.sqlite"

    @property
    def codex_session_index(self) -> Path:
        return self.codex_home / "session_index.jsonl"


def normalize_instance_slug(raw_value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (raw_value or "primary").strip()).strip("-._")
    return cleaned or "primary"


def resolve_runtime_context(
    instance_slug: str = "primary",
    *,
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> TelegramRuntimeContext:
    normalized = normalize_instance_slug(instance_slug)
    resolved_ai_root = Path(ai_root).expanduser() if ai_root else Path(
        os.getenv("ROBIN_AI_ROOT", str(DEFAULT_AI_ROOT))
    ).expanduser()
    local_secrets_root = Path(
        os.getenv("ROBIN_LOCAL_SECRETS_ROOT", str(resolved_ai_root / "local-secrets"))
    ).expanduser()

    if env_file:
        resolved_env_file = Path(env_file).expanduser()
    else:
        candidate = local_secrets_root / "telegram" / f"bot-{normalized}.env"
        resolved_env_file = candidate if candidate.exists() else SERVICE_ROOT / ".env"

    merged_env: dict[str, str] = {}
    for key, value in dotenv_values(resolved_env_file).items():
        if value is not None:
            merged_env[key] = value
    for key, value in os.environ.items():
        merged_env[key] = value

    chat_session_file = (
        SERVICE_ROOT / "chat_session_bindings.json"
        if normalized == "primary"
        else SERVICE_ROOT / f"chat_session_bindings.{normalized}.json"
    )
    output_root = resolved_ai_root / "outputs" / "telegram-openai-bot" / normalized

    return TelegramRuntimeContext(
        instance_slug=normalized,
        ai_root=resolved_ai_root,
        local_secrets_root=local_secrets_root,
        env_file=resolved_env_file,
        chat_session_file=chat_session_file,
        output_root=output_root,
        env=merged_env,
    )


def load_chat_session_bindings(
    instance_slug: str = "primary",
    *,
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, str]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    path = context.chat_session_file
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logging.exception("Failed to load chat session bindings from %s", path)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items() if isinstance(value, str) and value.strip()}


def get_chat_binding(
    chat_id: int,
    instance_slug: str = "primary",
    *,
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    bindings = load_chat_session_bindings(instance_slug, ai_root=ai_root, env_file=env_file)
    return {
        "ok": True,
        "instance_slug": context.instance_slug,
        "chat_id": int(chat_id),
        "thread_id": bindings.get(str(chat_id)),
        "chat_session_file": str(context.chat_session_file),
    }


def set_chat_binding(
    chat_id: int,
    thread_id: str,
    instance_slug: str = "primary",
    *,
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    bindings = load_chat_session_bindings(instance_slug, ai_root=ai_root, env_file=env_file)
    bindings[str(chat_id)] = thread_id
    context.chat_session_file.write_text(
        json.dumps(bindings, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "ok": True,
        "instance_slug": context.instance_slug,
        "chat_id": int(chat_id),
        "thread_id": thread_id,
        "chat_session_file": str(context.chat_session_file),
    }


def extract_first_url(text: str) -> str | None:
    match = URL_RE.search(text or "")
    return match.group(0) if match else None


def looks_like_obsidian_clip_request(text: str) -> bool:
    if not extract_first_url(text):
        return False
    lowered = (text or "").lower()
    return any(keyword in lowered for keyword in CLIP_REQUEST_KEYWORDS)


def send_telegram_message(
    chat_id: int,
    text: str,
    *,
    parse_mode: str | None = None,
    instance_slug: str = "primary",
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    bot_token = context.env.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        return {
            "ok": False,
            "error": f"Missing TELEGRAM_BOT_TOKEN for instance={context.instance_slug}",
            "instance_slug": context.instance_slug,
            "env_file": str(context.env_file),
        }

    payload: dict[str, Any] = {"chat_id": int(chat_id), "text": text}
    if parse_mode:
        payload["parse_mode"] = parse_mode

    response = requests.post(
        f"{DEFAULT_TELEGRAM_API_BASE}/bot{bot_token}/sendMessage",
        json=payload,
        timeout=DEFAULT_SEND_TIMEOUT_SECONDS,
    )
    if response.status_code >= 400:
        return {
            "ok": False,
            "error": response.text.strip() or f"Telegram API error {response.status_code}",
            "status_code": response.status_code,
            "instance_slug": context.instance_slug,
        }

    data = response.json()
    message = data.get("result") or {}
    return {
        "ok": bool(data.get("ok")),
        "instance_slug": context.instance_slug,
        "chat_id": int(chat_id),
        "telegram_message_id": message.get("message_id"),
        "raw": data,
    }


def clip_url_to_obsidian(
    *,
    chat_id: int | None,
    user_id: int | None,
    text: str,
    url: str | None = None,
    tags: list[str] | None = None,
    reply_mode: str | None = None,
    instance_slug: str = "primary",
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    resolved_url = url or extract_first_url(text)
    diagnostics: dict[str, Any] = {
        "instance_slug": context.instance_slug,
        "chat_id": chat_id,
        "user_id": user_id,
        "reply_mode": reply_mode,
        "env_file": str(context.env_file),
    }

    if not resolved_url:
        return {
            "ok": False,
            "source_url": None,
            "saved_path": None,
            "saved_rel_path": None,
            "tags": tags or [],
            "error": "No URL found in Telegram clip request.",
            "message_for_user": "没有识别到可剪藏的链接。",
            "diagnostics": diagnostics,
        }

    obsidian_bin = (context.env.get("OBSIDIAN_BIN") or "obsidian").strip() or "obsidian"
    if not _command_exists(obsidian_bin):
        return {
            "ok": False,
            "source_url": resolved_url,
            "saved_path": None,
            "saved_rel_path": None,
            "tags": tags or [],
            "error": f"Obsidian CLI not found: {obsidian_bin}",
            "message_for_user": f"Obsidian 剪藏失败：找不到 CLI：{obsidian_bin}",
            "diagnostics": diagnostics,
        }

    try:
        result = _run_obsidian_clip_request(context, text=text, url=resolved_url, tags=tags)
    except Exception as exc:
        logging.exception("Telegram clip capability failed")
        return {
            "ok": False,
            "source_url": resolved_url,
            "saved_path": None,
            "saved_rel_path": None,
            "tags": tags or [],
            "error": str(exc),
            "message_for_user": f"Obsidian 剪藏失败：{exc}",
            "diagnostics": diagnostics,
        }

    result["diagnostics"] = diagnostics
    return result


def route_to_codex(
    *,
    chat_id: int,
    user_id: int | None,
    text: str,
    mode: str | None = None,
    image_paths: list[str] | None = None,
    instance_slug: str = "primary",
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    requested_mode = (mode or "").strip().lower() or None
    default_mode = (context.env.get("CODEX_SESSION_MODE") or "resume_last").strip().lower() or "resume_last"
    resolved_mode = requested_mode or default_mode

    if resolved_mode not in {"resume_last", "new_thread", "stateless"}:
        return {
            "ok": False,
            "reply": "",
            "thread_id": None,
            "bound_thread_id": None,
            "run_mode": resolved_mode,
            "created_new_thread": False,
            "error": f"Unsupported Codex routing mode: {resolved_mode}",
            "diagnostics": {
                "instance_slug": context.instance_slug,
                "chat_id": chat_id,
                "user_id": user_id,
                "requested_mode": requested_mode,
                "default_mode": default_mode,
                "visibility_synced": False,
            },
        }

    existing_binding = get_chat_binding(
        chat_id=chat_id,
        instance_slug=context.instance_slug,
        ai_root=context.ai_root,
        env_file=context.env_file,
    ).get("thread_id")
    session_id = None if resolved_mode in {"stateless", "new_thread"} else existing_binding

    try:
        reply, thread_id = _call_codex(context, text, resolved_mode, session_id, image_paths)
    except Exception as exc:
        logging.exception("Telegram Codex routing failed")
        return {
            "ok": False,
            "reply": "",
            "thread_id": None,
            "bound_thread_id": existing_binding,
            "run_mode": resolved_mode,
            "created_new_thread": False,
            "error": str(exc),
            "diagnostics": {
                "instance_slug": context.instance_slug,
                "chat_id": chat_id,
                "user_id": user_id,
                "requested_mode": requested_mode,
                "default_mode": default_mode,
                "input_session_id": session_id,
                "visibility_synced": False,
            },
        }

    bound_thread_id = None if resolved_mode == "stateless" else (thread_id or session_id)
    if bound_thread_id:
        set_chat_binding(
            chat_id=chat_id,
            thread_id=bound_thread_id,
            instance_slug=context.instance_slug,
            ai_root=context.ai_root,
            env_file=context.env_file,
        )

    visibility_synced = False
    if bound_thread_id:
        try:
            _sync_thread_visibility(context, bound_thread_id, text if thread_id else None)
            visibility_synced = True
        except Exception:
            logging.exception("Failed to sync Codex thread visibility")

    return {
        "ok": True,
        "reply": reply,
        "thread_id": thread_id,
        "bound_thread_id": bound_thread_id,
        "run_mode": resolved_mode,
        "created_new_thread": bool(thread_id and resolved_mode == "new_thread"),
        "error": None,
        "diagnostics": {
            "instance_slug": context.instance_slug,
            "chat_id": chat_id,
            "user_id": user_id,
            "requested_mode": requested_mode,
            "default_mode": default_mode,
            "input_session_id": session_id,
            "visibility_synced": visibility_synced,
        },
    }


def route_to_task(
    *,
    chat_id: int,
    text: str,
    instance_slug: str = "primary",
    ai_root: str | Path | None = None,
    env_file: str | Path | None = None,
    skip_dida_refresh: bool = False,
) -> dict[str, Any]:
    context = resolve_runtime_context(instance_slug, ai_root=ai_root, env_file=env_file)
    script = Path(
        context.env.get(
            "LINEAR_WORK_OS_SCRIPT",
            str(context.ai_root / "04-tools-efficiency" / "task-management" / "scripts" / "linear_work_os.py"),
        )
    ).expanduser()
    python_bin = (context.env.get("LINEAR_WORK_OS_PYTHON") or os.sys.executable).strip() or os.sys.executable

    if not script.exists():
        return {
            "ok": False,
            "handled": False,
            "reply": "",
            "error": f"Linear Work OS script not found: {script}",
            "diagnostics": {
                "instance_slug": context.instance_slug,
                "chat_id": chat_id,
                "script": str(script),
                "command": None,
            },
        }

    primary = _run_linear_work_os_command(
        python_bin=python_bin,
        script=script,
        command="telegram-reply",
        chat_id=chat_id,
        text=text,
        ai_root=context.ai_root,
        skip_dida_refresh=skip_dida_refresh,
    )
    if primary.get("handled"):
        primary.setdefault("ok", True)
        primary.setdefault("diagnostics", {})
        primary["diagnostics"].update(
            {
                "instance_slug": context.instance_slug,
                "chat_id": chat_id,
                "script": str(script),
                "command": "telegram-reply",
            }
        )
        return primary

    fallback = _run_linear_work_os_command(
        python_bin=python_bin,
        script=script,
        command="telegram-query",
        chat_id=chat_id,
        text=text,
        ai_root=context.ai_root,
        skip_dida_refresh=skip_dida_refresh,
    )
    fallback.setdefault("ok", bool(fallback.get("handled")))
    fallback.setdefault("diagnostics", {})
    fallback["diagnostics"].update(
        {
            "instance_slug": context.instance_slug,
            "chat_id": chat_id,
            "script": str(script),
            "command": "telegram-query",
        }
    )
    return fallback


def _command_exists(command: str) -> bool:
    if command.startswith("/"):
        return Path(command).exists()
    result = subprocess.run(["/usr/bin/which", command], capture_output=True, text=True)
    return result.returncode == 0


def _run_linear_work_os_command(
    *,
    python_bin: str,
    script: Path,
    command: str,
    chat_id: int,
    text: str,
    ai_root: Path,
    skip_dida_refresh: bool,
) -> dict[str, Any]:
    cmd = [python_bin, str(script), command, "--chat-id", str(chat_id), "--text", text]
    if skip_dida_refresh and command == "telegram-query":
        cmd.append("--skip-dida-refresh")

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(ai_root),
    )
    if proc.returncode != 0:
        logging.warning("linear-work-os %s failed: %s", command, proc.stderr or proc.stdout)
        return {
            "ok": False,
            "handled": False,
            "reply": "",
            "error": (proc.stderr or proc.stdout).strip() or f"linear-work-os {command} failed",
        }

    raw = (proc.stdout or "").strip()
    if not raw:
        return {"ok": False, "handled": False, "reply": "", "error": None}

    try:
        payload = json.loads(raw.splitlines()[-1])
    except json.JSONDecodeError:
        logging.warning("linear-work-os returned non-json payload: %s", raw)
        return {
            "ok": False,
            "handled": False,
            "reply": "",
            "error": "linear-work-os returned non-json payload",
        }

    if not isinstance(payload, dict):
        return {"ok": False, "handled": False, "reply": "", "error": "linear-work-os returned non-dict payload"}
    return payload


def _resolve_codex_bin(context: TelegramRuntimeContext) -> str:
    configured = (context.env.get("CODEX_BIN") or "").strip()
    if configured:
        return configured
    found = shutil.which("codex")
    if found:
        return found
    fallback = "/Applications/Codex.app/Contents/Resources/codex"
    if os.path.exists(fallback):
        return fallback
    raise FileNotFoundError(
        "找不到 codex 可执行文件。请在 .env 设置 CODEX_BIN=/Applications/Codex.app/Contents/Resources/codex"
    )


def _codex_default_workdir(context: TelegramRuntimeContext) -> str:
    return (context.env.get("CODEX_DEFAULT_WORKDIR") or str(context.ai_root.parent)).strip()


def _codex_timeout_seconds(context: TelegramRuntimeContext) -> int:
    raw = (context.env.get("CODEX_TIMEOUT_SECONDS") or str(DEFAULT_CODEX_TIMEOUT_SECONDS)).strip()
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_CODEX_TIMEOUT_SECONDS


def _sidebar_title(text: str, limit: int = 96) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _sync_session_index(context: TelegramRuntimeContext, thread_id: str, title: str) -> None:
    entry = {
        "id": thread_id,
        "thread_name": _sidebar_title(title),
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }

    existing: list[dict[str, Any]] = []
    if context.codex_session_index.exists():
        for raw_line in context.codex_session_index.read_text(encoding="utf-8").splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                item = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if item.get("id") == thread_id:
                continue
            existing.append(item)

    existing.append(entry)
    context.codex_session_index.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in existing) + "\n",
        encoding="utf-8",
    )


def _sync_thread_row(context: TelegramRuntimeContext, thread_id: str, title: str | None = None) -> None:
    if not context.codex_state_db.exists():
        return

    update_ts = int(time.time())
    with sqlite3.connect(context.codex_state_db) as conn:
        row = conn.execute("SELECT title FROM threads WHERE id = ?", (thread_id,)).fetchone()
        if not row:
            return

        final_title = row[0] or ""
        if title:
            candidate = _sidebar_title(title)
            if not final_title or len(final_title) > 140:
                final_title = candidate

        conn.execute(
            """
            UPDATE threads
            SET source = 'vscode',
                updated_at = CASE WHEN updated_at < ? THEN ? ELSE updated_at END,
                has_user_event = 1,
                title = CASE WHEN ? != '' THEN ? ELSE title END
            WHERE id = ?
            """,
            (update_ts, update_ts, final_title, final_title, thread_id),
        )
        conn.commit()


def _sync_thread_visibility(context: TelegramRuntimeContext, thread_id: str | None, title: str | None = None) -> None:
    if not thread_id:
        return
    chosen_title = _sidebar_title(title or thread_id)
    _sync_session_index(context, thread_id, chosen_title)
    _sync_thread_row(context, thread_id, chosen_title)


def _extract_codex_result_from_json_stdout(stdout: str) -> tuple[str, str | None]:
    chunks: list[str] = []
    thread_id: str | None = None
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "thread.started":
            candidate = event.get("thread_id")
            if isinstance(candidate, str) and candidate.strip():
                thread_id = candidate.strip()
            continue
        if event.get("type") != "item.completed":
            continue
        item = event.get("item")
        if not isinstance(item, dict) or item.get("type") != "agent_message":
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            chunks.append(text.strip())
    return "\n".join(chunks).strip(), thread_id


def _run_codex_command(context: TelegramRuntimeContext, cmd: list[str]) -> tuple[str, str | None]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_codex_timeout_seconds(context),
            check=False,
            cwd=_codex_default_workdir(context),
        )
    except subprocess.TimeoutExpired:
        return f"Codex 执行超时（>{_codex_timeout_seconds(context)}秒），请拆小任务再试。", None

    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        return f"Codex 执行失败（exit={proc.returncode}）：\n{stderr[:1200] or '无错误输出'}", None

    parsed, thread_id = _extract_codex_result_from_json_stdout(proc.stdout or "")
    if parsed:
        return parsed, thread_id
    return "Codex 执行完成，但未解析到文本输出。", thread_id


def _call_codex(
    context: TelegramRuntimeContext,
    user_text: str,
    mode: str,
    session_id: str | None,
    image_paths: list[str] | None = None,
) -> tuple[str, str | None]:
    codex_bin = _resolve_codex_bin(context)
    image_args: list[str] = []
    for image_path in image_paths or []:
        image_args.extend(["-i", image_path])

    if session_id:
        cmd = [
            codex_bin,
            "exec",
            "resume",
            "--skip-git-repo-check",
            "--json",
            *image_args,
            session_id,
            user_text,
        ]
        return _run_codex_command(context, cmd)

    if mode == "resume_last":
        cmd = [
            codex_bin,
            "exec",
            "resume",
            "--last",
            "--skip-git-repo-check",
            "--json",
            *image_args,
            user_text,
        ]
        return _run_codex_command(context, cmd)

    if mode == "stateless":
        cmd = [
            codex_bin,
            "exec",
            "-C",
            _codex_default_workdir(context),
            "--skip-git-repo-check",
            "--ephemeral",
            "--json",
            *image_args,
            user_text,
        ]
        return _run_codex_command(context, cmd)

    cmd = [
        codex_bin,
        "exec",
        "-C",
        _codex_default_workdir(context),
        "--skip-git-repo-check",
        "--json",
        *image_args,
        user_text,
    ]
    return _run_codex_command(context, cmd)


def _extract_clip_tags(text: str, url: str, explicit_tags: list[str] | None = None) -> list[str]:
    tags = ["telegram", "clippings", "web-clip"]
    if explicit_tags:
        tags.extend(explicit_tags)
    for raw in re.findall(r"#([A-Za-z0-9_\-/\u4e00-\u9fff]+)", text or ""):
        cleaned = raw.strip().strip("#").strip()
        if cleaned:
            tags.append(cleaned)
    host = urllib.parse.urlparse(url).netloc.lower().strip()
    if host:
        host = host.replace("www.", "")
        tags.append(f"{CLIP_TAG_PREFIX}{host}")
    deduped: list[str] = []
    seen: set[str] = set()
    for item in tags:
        normalized = item.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        deduped.append(normalized)
    return deduped


def _obsidian_vault_root(context: TelegramRuntimeContext) -> Path:
    vault = (context.env.get("OBSIDIAN_VAULT") or DEFAULT_OBSIDIAN_VAULT).strip() or DEFAULT_OBSIDIAN_VAULT
    obsidian_bin = (context.env.get("OBSIDIAN_BIN") or "obsidian").strip() or "obsidian"
    proc = subprocess.run(
        [obsidian_bin, f"vault={vault}", "vault", "info=path"],
        capture_output=True,
        text=True,
        cwd=str(context.ai_root),
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Obsidian vault path query failed")
    for line in proc.stdout.splitlines():
        candidate = line.strip()
        if candidate.startswith("/"):
            return Path(candidate)
    raise RuntimeError("Obsidian vault path not found in CLI output")


def _obsidian_run(context: TelegramRuntimeContext, *args: str) -> subprocess.CompletedProcess[str]:
    vault = (context.env.get("OBSIDIAN_VAULT") or DEFAULT_OBSIDIAN_VAULT).strip() or DEFAULT_OBSIDIAN_VAULT
    obsidian_bin = (context.env.get("OBSIDIAN_BIN") or "obsidian").strip() or "obsidian"
    return subprocess.run(
        [obsidian_bin, f"vault={vault}", *args],
        capture_output=True,
        text=True,
        cwd=str(context.ai_root),
    )


def _obsidian_prime_webviewer_page(context: TelegramRuntimeContext) -> None:
    enabled = (context.env.get("OBSIDIAN_WEBVIEWER_PRIME_ENABLED") or str(DEFAULT_OBSIDIAN_WEBVIEWER_PRIME_ENABLED))
    if enabled.strip().lower() not in {"1", "true", "yes", "on"}:
        return
    script = """
    (async () => {
      const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
      const discoveredUrls = new Set();
      const rememberUrl = (value) => {
        if (!value) return;
        for (const part of String(value).split(',')) {
          const candidate = part.trim().split(/\\s+/)[0];
          if (candidate && /^(https?:|data:|blob:|\\/)/.test(candidate)) {
            discoveredUrls.add(candidate);
          }
        }
      };
      const waitForVisibleImages = async (timeoutMs = 1800) => {
        const visible = Array.from(document.images).filter((img) => {
          const rect = img.getBoundingClientRect();
          return rect.bottom >= -200 && rect.top <= window.innerHeight + 400;
        });
        const pending = visible.filter((img) => !img.complete || !img.naturalWidth);
        if (!pending.length) return;
        await Promise.race([
          Promise.allSettled(
            pending.map(
              (img) =>
                new Promise((resolve) => {
                  const done = () => resolve(true);
                  img.addEventListener('load', done, { once: true });
                  img.addEventListener('error', done, { once: true });
                })
            )
          ),
          sleep(timeoutMs),
        ]);
      };
      const assignLazySources = () => {
        for (const img of Array.from(document.querySelectorAll('img'))) {
          const dataSrc = img.getAttribute('data-src') || img.getAttribute('data-original') || img.getAttribute('data-lazy-src');
          const dataSrcSet = img.getAttribute('data-srcset') || img.getAttribute('data-lazy-srcset');
          const currentSrc = img.getAttribute('src') || '';
          const shouldPromoteDataSrc = dataSrc && (!currentSrc || currentSrc.startsWith('data:') || currentSrc.includes('placeholder') || !img.naturalWidth);
          if (shouldPromoteDataSrc) img.setAttribute('src', dataSrc);
          if (dataSrcSet && (!img.getAttribute('srcset') || !img.naturalWidth)) img.setAttribute('srcset', dataSrcSet);
          img.loading = 'eager';
          img.decoding = 'sync';
          rememberUrl(img.currentSrc || img.getAttribute('src'));
          rememberUrl(img.getAttribute('srcset'));
          rememberUrl(dataSrc);
          rememberUrl(dataSrcSet);
        }
      };
      const preloadDiscoveredImages = async () => {
        const urls = Array.from(discoveredUrls).filter(Boolean).slice(0, 80);
        await Promise.allSettled(
          urls.map(
            (url) =>
              new Promise((resolve) => {
                const img = new Image();
                img.loading = 'eager';
                img.decoding = 'sync';
                img.referrerPolicy = 'no-referrer';
                const done = () => resolve(true);
                img.onload = done;
                img.onerror = done;
                img.src = url;
                if (img.decode) img.decode().then(done).catch(done);
                setTimeout(done, 2500);
              })
          )
        );
      };
      const triggerHover = () => {
        for (const el of Array.from(document.querySelectorAll('img, picture, figure, [role="img"], [data-testid], article a, article div'))) {
          el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true, cancelable: true, view: window }));
          el.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true, cancelable: true, view: window }));
        }
      };
      const primeAtCurrentScroll = async (pauseMs = 950) => {
        assignLazySources();
        triggerHover();
        await sleep(pauseMs);
        assignLazySources();
        await waitForVisibleImages();
      };
      assignLazySources();
      triggerHover();
      const maxScroll = Math.max(document.body.scrollHeight, document.documentElement.scrollHeight, window.innerHeight);
      const stepSize = Math.max(320, Math.floor(window.innerHeight * 0.55));
      const positions = [];
      for (let y = 0; y <= maxScroll; y += stepSize) {
        positions.push(y);
      }
      if (!positions.length || positions[positions.length - 1] !== maxScroll) {
        positions.push(maxScroll);
      }
      for (const y of positions) {
        window.scrollTo(0, y);
        await primeAtCurrentScroll();
      }
      await sleep(1400);
      await waitForVisibleImages(2200);
      await preloadDiscoveredImages();
      for (const y of positions.slice().reverse()) {
        window.scrollTo(0, y);
        await primeAtCurrentScroll(500);
      }
      await preloadDiscoveredImages();
      window.scrollTo(0, 0);
      await primeAtCurrentScroll(1200);
      await waitForVisibleImages(2600);
      return Array.from(document.images).length;
    })()
    """.strip()
    _obsidian_run(context, "eval", f"code={script}")


def _markdown_snapshot(vault_root: Path) -> dict[str, float]:
    snapshot: dict[str, float] = {}
    for path in vault_root.rglob("*.md"):
        try:
            snapshot[str(path.relative_to(vault_root))] = path.stat().st_mtime
        except OSError:
            continue
    return snapshot


def _detect_recent_clip(vault_root: Path, before: dict[str, float]) -> Path | None:
    after = _markdown_snapshot(vault_root)
    candidates: list[tuple[float, Path]] = []
    for rel_path, mtime in after.items():
        previous = before.get(rel_path, 0.0)
        if mtime <= previous:
            continue
        candidates.append((mtime, vault_root / rel_path))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _clip_body_text(path: Path) -> str:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    in_frontmatter = False
    body_lines: list[str] = []
    for index, line in enumerate(raw.splitlines()):
        if index == 0 and line.strip() == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if line.strip() == "---":
                in_frontmatter = False
            continue
        body_lines.append(line)
    return "\n".join(body_lines).strip()


def _clip_looks_complete(context: TelegramRuntimeContext, path: Path, url: str) -> bool:
    min_chars = int(
        context.env.get("OBSIDIAN_CLIP_MIN_BODY_CHARS", str(DEFAULT_OBSIDIAN_CLIP_MIN_BODY_CHARS))
    )
    body = _clip_body_text(path)
    if len(body) < min_chars:
        return False
    lowered = body.lower()
    if "loading" in lowered or "加载中" in body:
        return False
    if body.strip() in {url.strip(), f"[{url}]({url})"}:
        return False
    return True


def _clip_destination_name(path: Path) -> str:
    return path.name if path.suffix.lower() == ".md" else f"{path.name}.md"


def _clip_move_target(context: TelegramRuntimeContext, vault_root: Path, saved_path: Path) -> tuple[str, Path]:
    clippings_dir_name = (
        context.env.get("OBSIDIAN_CLIPPINGS_DIR") or DEFAULT_OBSIDIAN_CLIPPINGS_DIR
    ).strip() or DEFAULT_OBSIDIAN_CLIPPINGS_DIR
    clippings_dir = vault_root / clippings_dir_name
    clippings_dir.mkdir(parents=True, exist_ok=True)
    target_name = _clip_destination_name(saved_path)
    target_path = clippings_dir / target_name
    if target_path == saved_path:
        return f"{clippings_dir_name}/{target_name}", target_path
    stem = target_path.stem
    suffix = target_path.suffix
    counter = 2
    while target_path.exists():
        target_path = clippings_dir / f"{stem}__v{counter:02d}{suffix}"
        counter += 1
    return str(target_path.relative_to(vault_root)), target_path


def _run_obsidian_clip_request(
    context: TelegramRuntimeContext,
    *,
    text: str,
    url: str,
    tags: list[str] | None,
) -> dict[str, Any]:
    vault_root = _obsidian_vault_root(context)
    before = _markdown_snapshot(vault_root)
    open_proc = _obsidian_run(context, "web", f"url={url}")
    if open_proc.returncode != 0:
        raise RuntimeError(open_proc.stderr.strip() or open_proc.stdout.strip() or "Obsidian web open failed")

    _obsidian_prime_webviewer_page(context)

    retry_count = int(
        context.env.get("OBSIDIAN_WEBVIEWER_SAVE_RETRY_COUNT", str(DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_RETRY_COUNT))
    )
    initial_delay = float(
        context.env.get(
            "OBSIDIAN_WEBVIEWER_SAVE_DELAY_SECONDS",
            str(DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_DELAY_SECONDS),
        )
    )
    retry_delay = float(
        context.env.get(
            "OBSIDIAN_WEBVIEWER_SAVE_RETRY_DELAY_SECONDS",
            str(DEFAULT_OBSIDIAN_WEBVIEWER_SAVE_RETRY_DELAY_SECONDS),
        )
    )

    saved_path: Path | None = None
    for attempt in range(retry_count + 1):
        time.sleep(initial_delay if attempt == 0 else retry_delay)
        save_proc = _obsidian_run(context, "command", "id=webviewer:save-to-vault")
        if save_proc.returncode != 0:
            raise RuntimeError(save_proc.stderr.strip() or save_proc.stdout.strip() or "Obsidian save-to-vault failed")
        saved_path = _detect_recent_clip(vault_root, before)
        if saved_path is None:
            continue
        if _clip_looks_complete(context, saved_path, url):
            break
        before = _markdown_snapshot(vault_root)
        saved_path = None

    if saved_path is None:
        raise RuntimeError("已多次尝试保存，但网页内容仍未加载完整。建议稍后重试，或先在 Obsidian 中手动确认网页已加载。")

    target_rel, target_abs = _clip_move_target(context, vault_root, saved_path)
    if target_abs != saved_path:
        move_proc = _obsidian_run(context, "move", f"path={saved_path.relative_to(vault_root)}", f"to={target_rel}")
        if move_proc.returncode != 0:
            raise RuntimeError(move_proc.stderr.strip() or move_proc.stdout.strip() or "Obsidian move failed")
        saved_path = target_abs

    resolved_tags = _extract_clip_tags(text, url, explicit_tags=tags)
    tag_value = ",".join(resolved_tags)
    _obsidian_run(context, "property:set", f"path={target_rel}", "name=tags", f"value={tag_value}", "type=list")
    _obsidian_run(context, "property:set", f"path={target_rel}", "name=source_url", f"value={url}", "type=text")
    _obsidian_run(
        context,
        "property:set",
        f"path={target_rel}",
        "name=clipped_at",
        f"value={datetime.now().astimezone().date().isoformat()}",
        "type=date",
    )

    return {
        "ok": True,
        "source_url": url,
        "saved_path": str(saved_path),
        "saved_rel_path": target_rel,
        "tags": resolved_tags,
        "error": None,
        "message_for_user": (
            "已保存到 Obsidian Clippings。\n"
            f"文件：{target_rel}\n"
            f"来源：{url}\n"
            f"标签：{', '.join(resolved_tags)}"
        ).strip(),
    }

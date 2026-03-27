#!/usr/bin/env python3
"""Telegram <-> OpenAI relay bot (long polling)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Final
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from telegram import Message, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
import telegram_capabilities as telegram_caps

SERVICE_ROOT = Path(__file__).resolve().parent


def _parse_runtime_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--instance", default=os.getenv("ROBIN_TELEGRAM_BOT_INSTANCE", "primary"))
    parser.add_argument("--env-file", default=os.getenv("ROBIN_TELEGRAM_BOT_ENV_FILE", ""))
    args, _ = parser.parse_known_args()
    return args


def _normalize_instance_slug(raw_value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (raw_value or "primary").strip()).strip("-._")
    return cleaned or "primary"


RUNTIME_ARGS = _parse_runtime_args()
INSTANCE_SLUG = _normalize_instance_slug(RUNTIME_ARGS.instance)
AI_ROOT = Path(os.getenv("ROBIN_AI_ROOT", str(SERVICE_ROOT.parents[1]))).expanduser()
LOCAL_SECRETS_ROOT = Path(
    os.getenv("ROBIN_LOCAL_SECRETS_ROOT", str(AI_ROOT / "local-secrets"))
).expanduser()


def _resolve_env_file() -> Path:
    explicit = (RUNTIME_ARGS.env_file or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    local_secrets_env = LOCAL_SECRETS_ROOT / "telegram" / f"bot-{INSTANCE_SLUG}.env"
    if local_secrets_env.exists():
        return local_secrets_env
    return SERVICE_ROOT / ".env"


ENV_FILE = _resolve_env_file()
load_dotenv(dotenv_path=ENV_FILE)
CHAT_SESSION_FILE = (
    SERVICE_ROOT / "chat_session_bindings.json"
    if INSTANCE_SLUG == "primary"
    else SERVICE_ROOT / f"chat_session_bindings.{INSTANCE_SLUG}.json"
)
CODEX_HOME = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex"))).expanduser()
CODEX_STATE_DB = CODEX_HOME / "state_5.sqlite"
CODEX_SESSION_INDEX = CODEX_HOME / "session_index.jsonl"
OUTPUT_ROOT = AI_ROOT / "outputs" / "telegram-openai-bot" / INSTANCE_SLUG

OPENAI_API_URL: Final[str] = "https://api.openai.com/v1/responses"
TELEGRAM_BOT_TOKEN: Final[str] = os.getenv("TELEGRAM_BOT_TOKEN", "")
OPENAI_API_KEY: Final[str] = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL: Final[str] = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
SYSTEM_PROMPT: Final[str] = os.getenv(
    "SYSTEM_PROMPT",
    "You are a concise, helpful assistant. Reply in Chinese by default if user writes Chinese.",
)
ALLOWED_TELEGRAM_USER_IDS: Final[set[int]] = {
    int(x.strip()) for x in os.getenv("ALLOWED_TELEGRAM_USER_IDS", "").split(",") if x.strip()
}
CODEX_DEFAULT_WORKDIR: Final[str] = os.getenv(
    "CODEX_DEFAULT_WORKDIR", str(AI_ROOT.parent)
)
CODEX_BIN: Final[str] = os.getenv("CODEX_BIN", "").strip()
DEFAULT_BACKEND: Final[str] = os.getenv("DEFAULT_BACKEND", "openai").strip().lower()
CODEX_SESSION_MODE: Final[str] = os.getenv("CODEX_SESSION_MODE", "resume_last").strip().lower()
CODEX_TIMEOUT_SECONDS: Final[int] = int(os.getenv("CODEX_TIMEOUT_SECONDS", "420"))
QUICK_ACK_ENABLED: Final[bool] = os.getenv("QUICK_ACK_ENABLED", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
QUICK_ACK_TEXT: Final[str] = os.getenv(
    "QUICK_ACK_TEXT", "Robin，收到，我现在马上处理。"
)
WRITE_CONFIRM_ENABLED: Final[bool] = os.getenv(
    "WRITE_CONFIRM_ENABLED", "true"
).strip().lower() in {"1", "true", "yes", "on"}
WRITE_CONFIRM_PROMPT: Final[str] = os.getenv(
    "WRITE_CONFIRM_PROMPT", "检测到这条请求涉及写入操作。当前为只读模式，是否切换可写模式继续？请回复“是”或“否”。"
)
WRITE_CONFIRM_ACCEPT_TEXT: Final[str] = os.getenv(
    "WRITE_CONFIRM_ACCEPT_TEXT", "收到，已切换可写模式，正在处理。"
)
LINEAR_WORK_OS_ENABLED: Final[bool] = os.getenv(
    "LINEAR_WORK_OS_ENABLED", "true"
).strip().lower() in {"1", "true", "yes", "on"}
LINEAR_WORK_OS_SCRIPT: Final[str] = os.getenv(
    "LINEAR_WORK_OS_SCRIPT",
    str(AI_ROOT / "04-tools-efficiency" / "task-management" / "scripts" / "linear_work_os.py"),
)
LINEAR_WORK_OS_PYTHON: Final[str] = os.getenv("LINEAR_WORK_OS_PYTHON", sys.executable)
OBSIDIAN_BIN: Final[str] = os.getenv("OBSIDIAN_BIN", "obsidian").strip() or "obsidian"
OBSIDIAN_VAULT: Final[str] = os.getenv("OBSIDIAN_VAULT", "Robin_AIagent").strip() or "Robin_AIagent"
OBSIDIAN_CLIPPINGS_DIR: Final[str] = os.getenv("OBSIDIAN_CLIPPINGS_DIR", "Clippings").strip() or "Clippings"
OBSIDIAN_WEBVIEWER_SAVE_DELAY_SECONDS: Final[float] = float(
    os.getenv("OBSIDIAN_WEBVIEWER_SAVE_DELAY_SECONDS", "6.0")
)
OBSIDIAN_WEBVIEWER_SAVE_RETRY_COUNT: Final[int] = int(
    os.getenv("OBSIDIAN_WEBVIEWER_SAVE_RETRY_COUNT", "2")
)
OBSIDIAN_WEBVIEWER_SAVE_RETRY_DELAY_SECONDS: Final[float] = float(
    os.getenv("OBSIDIAN_WEBVIEWER_SAVE_RETRY_DELAY_SECONDS", "4.0")
)
OBSIDIAN_CLIP_MIN_BODY_CHARS: Final[int] = int(
    os.getenv("OBSIDIAN_CLIP_MIN_BODY_CHARS", "280")
)
OBSIDIAN_WEBVIEWER_PRIME_ENABLED: Final[bool] = os.getenv(
    "OBSIDIAN_WEBVIEWER_PRIME_ENABLED", "true"
).strip().lower() in {"1", "true", "yes", "on"}

WRITE_KEYWORDS: Final[tuple[str, ...]] = (
    "写入",
    "写到",
    "写进",
    "保存",
    "更新",
    "新增",
    "创建",
    "持久化",
    "归档",
    "同步",
    "记住",
    "记录到",
)
YES_WORDS: Final[set[str]] = {"是", "好的", "好", "yes", "y", "ok", "可以", "确认"}
NO_WORDS: Final[set[str]] = {"否", "不", "不要", "no", "n", "取消"}
URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>()\[\]{}\"']+")
CLIP_REQUEST_KEYWORDS: Final[tuple[str, ...]] = (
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
CLIP_TAG_PREFIX: Final[str] = "clip/"

# In-memory per-chat pending write requests. Cleared on bot restart.
PENDING_WRITE_REQUESTS: dict[int, str] = {}
IMAGE_SUFFIXES: Final[set[str]] = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
}
ATTACHMENT_MARKDOWN_RE: Final[re.Pattern[str]] = re.compile(
    r"\[[^\]]+\]\((/[^)\n]+)\)|!\[[^\]]*\]\((/[^)\n]+)\)"
)
ABSOLUTE_PATH_RE: Final[re.Pattern[str]] = re.compile(r"(?P<path>/[^\s<>()\[\]{}\"']+)")


def _load_chat_session_bindings() -> dict[str, str]:
    return telegram_caps.load_chat_session_bindings(INSTANCE_SLUG)


CHAT_SESSION_BINDINGS: dict[str, str] = _load_chat_session_bindings()


def _save_chat_session_bindings() -> None:
    CHAT_SESSION_FILE.write_text(
        json.dumps(CHAT_SESSION_BINDINGS, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _extract_first_url(text: str) -> str | None:
    return telegram_caps.extract_first_url(text)


def _looks_like_obsidian_clip_request(text: str) -> bool:
    return telegram_caps.looks_like_obsidian_clip_request(text)


def _extract_clip_tags(text: str, url: str) -> list[str]:
    tags = ["telegram", "clippings", "web-clip"]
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


def _obsidian_vault_root() -> Path:
    proc = subprocess.run(
        [OBSIDIAN_BIN, f'vault={OBSIDIAN_VAULT}', "vault", "info=path"],
        capture_output=True,
        text=True,
        cwd=str(AI_ROOT),
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "Obsidian vault path query failed")
    for line in proc.stdout.splitlines():
        candidate = line.strip()
        if candidate.startswith("/"):
            return Path(candidate)
    raise RuntimeError("Obsidian vault path not found in CLI output")


def _obsidian_run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [OBSIDIAN_BIN, f'vault={OBSIDIAN_VAULT}', *args],
        capture_output=True,
        text=True,
        cwd=str(AI_ROOT),
    )


def _obsidian_prime_webviewer_page() -> None:
    if not OBSIDIAN_WEBVIEWER_PRIME_ENABLED:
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
    _obsidian_run("eval", f"code={script}")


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


def _clip_looks_complete(path: Path, url: str) -> bool:
    body = _clip_body_text(path)
    if len(body) < OBSIDIAN_CLIP_MIN_BODY_CHARS:
        return False
    lowered = body.lower()
    if "loading" in lowered or "加载中" in body:
        return False
    if body.strip() in {url.strip(), f"[{url}]({url})"}:
        return False
    return True


def _clip_destination_name(path: Path) -> str:
    return path.name if path.suffix.lower() == ".md" else f"{path.name}.md"


def _clip_move_target(vault_root: Path, saved_path: Path) -> tuple[str, Path]:
    clippings_dir = vault_root / OBSIDIAN_CLIPPINGS_DIR
    clippings_dir.mkdir(parents=True, exist_ok=True)
    target_name = _clip_destination_name(saved_path)
    target_path = clippings_dir / target_name
    if target_path == saved_path:
        return f"{OBSIDIAN_CLIPPINGS_DIR}/{target_name}", target_path
    stem = target_path.stem
    suffix = target_path.suffix
    counter = 2
    while target_path.exists():
        target_path = clippings_dir / f"{stem}__v{counter:02d}{suffix}"
        counter += 1
    return str(target_path.relative_to(vault_root)), target_path


def _run_obsidian_clip_request(user_text: str) -> dict[str, object]:
    result = telegram_caps.clip_url_to_obsidian(
        chat_id=None,
        user_id=None,
        text=user_text,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )
    if not result.get("ok"):
        return {"handled": True, "error": result.get("error")}
    return {
        "handled": True,
        "path": result.get("saved_rel_path"),
        "url": result.get("source_url"),
        "tags": ", ".join(result.get("tags") or []),
        "message_for_user": result.get("message_for_user"),
    }


def _get_bound_thread_id(chat_id: int | None) -> str | None:
    if chat_id is None:
        return None
    payload = telegram_caps.get_chat_binding(
        chat_id,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )
    thread_id = payload.get("thread_id")
    return str(thread_id) if thread_id else None


def _bind_thread_id(chat_id: int | None, thread_id: str | None) -> None:
    if chat_id is None or not thread_id:
        return
    telegram_caps.set_chat_binding(
        chat_id,
        thread_id,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )


def _sidebar_title(text: str, limit: int = 96) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _sync_session_index(thread_id: str, title: str) -> None:
    entry = {
        "id": thread_id,
        "thread_name": _sidebar_title(title),
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }

    existing: list[dict[str, str]] = []
    if CODEX_SESSION_INDEX.exists():
        for raw_line in CODEX_SESSION_INDEX.read_text(encoding="utf-8").splitlines():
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
    CODEX_SESSION_INDEX.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in existing) + "\n",
        encoding="utf-8",
    )


def _sync_thread_row(thread_id: str, title: str | None = None) -> None:
    if not CODEX_STATE_DB.exists():
        return

    update_ts = int(time.time())
    with sqlite3.connect(CODEX_STATE_DB) as conn:
        row = conn.execute(
            "SELECT title FROM threads WHERE id = ?",
            (thread_id,),
        ).fetchone()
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


def _sync_thread_visibility(thread_id: str | None, title: str | None = None) -> None:
    if not thread_id:
        return
    chosen_title = _sidebar_title(title or thread_id)
    try:
        _sync_session_index(thread_id, chosen_title)
        _sync_thread_row(thread_id, chosen_title)
    except Exception:
        logging.exception("Failed to sync Codex thread visibility")


def _validate_env() -> None:
    if DEFAULT_BACKEND not in {"openai", "codex"}:
        raise RuntimeError("DEFAULT_BACKEND must be one of: openai, codex")
    if CODEX_SESSION_MODE not in {"resume_last", "stateless"}:
        raise RuntimeError("CODEX_SESSION_MODE must be one of: resume_last, stateless")

    missing = []
    if not TELEGRAM_BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")
    if not OPENAI_API_KEY:
        if DEFAULT_BACKEND == "openai":
            missing.append("OPENAI_API_KEY")
    if missing:
        raise RuntimeError(f"Missing required env vars: {', '.join(missing)}")


def _resolve_codex_bin() -> str:
    if CODEX_BIN:
        return CODEX_BIN
    found = shutil.which("codex")
    if found:
        return found
    fallback = "/Applications/Codex.app/Contents/Resources/codex"
    if os.path.exists(fallback):
        return fallback
    raise FileNotFoundError(
        "找不到 codex 可执行文件。请在 .env 设置 CODEX_BIN=/Applications/Codex.app/Contents/Resources/codex"
    )


def _is_allowed(update: Update) -> bool:
    if not ALLOWED_TELEGRAM_USER_IDS:
        return True
    user = update.effective_user
    return bool(user and user.id in ALLOWED_TELEGRAM_USER_IDS)


def _looks_like_write_request(text: str) -> bool:
    lower = text.strip().lower()
    return any(k in lower for k in WRITE_KEYWORDS)


def _is_yes(text: str) -> bool:
    return text.strip().lower() in YES_WORDS


def _is_no(text: str) -> bool:
    return text.strip().lower() in NO_WORDS


def _extract_text_from_response(data: dict) -> str:
    top_level = data.get("output_text")
    if isinstance(top_level, str) and top_level.strip():
        return top_level.strip()

    chunks: list[str] = []
    output_items = data.get("output")
    if isinstance(output_items, list):
        for item in output_items:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                # Responses API text parts are usually {type:"output_text", text:"..."}.
                text = part.get("text")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
    return "\n".join(chunks).strip()


def _attachment_run_dir() -> Path:
    day_dir = OUTPUT_ROOT / datetime.now().astimezone().strftime("%Y-%m-%d")
    target = day_dir / "attachments"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _safe_filename(name: str, fallback: str) -> str:
    raw = Path(name or fallback).name.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._")
    return cleaned or fallback


def _build_attachment_path(message: Message, original_name: str, fallback_suffix: str) -> Path:
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
    base_name = _safe_filename(original_name, f"attachment{fallback_suffix}")
    prefix = f"{stamp}__chat{message.chat_id}__msg{message.message_id}"
    return _attachment_run_dir() / f"{prefix}__{base_name}"


async def _download_telegram_file(update: Update, telegram_file_id: str, filename: str) -> Path:
    message = update.effective_message
    if message is None:
        raise RuntimeError("No Telegram message available for download")
    telegram_file = await message.get_bot().get_file(telegram_file_id)
    target = _build_attachment_path(message, filename, Path(filename).suffix or ".bin")
    await telegram_file.download_to_drive(custom_path=str(target))
    return target


def _extract_outbound_paths(reply: str) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()

    def _register(candidate: str) -> None:
        path = Path(candidate).expanduser()
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return
        if not resolved.is_file():
            return
        try:
            resolved.relative_to(OUTPUT_ROOT)
        except ValueError:
            return
        if resolved in seen:
            return
        seen.add(resolved)
        found.append(resolved)

    for match in ATTACHMENT_MARKDOWN_RE.finditer(reply):
        candidate = match.group(1) or match.group(2)
        if candidate:
            _register(candidate)

    for match in ABSOLUTE_PATH_RE.finditer(reply):
        _register(match.group("path"))

    return found


async def _send_reply_with_attachments(update: Update, reply: str) -> None:
    paths = _extract_outbound_paths(reply)
    await _reply_long_text(update, reply)
    if not paths:
        return

    message = update.effective_message
    if message is None:
        return

    for path in paths:
        if path.suffix.lower() in IMAGE_SUFFIXES:
            with path.open("rb") as handle:
                await message.reply_photo(photo=handle, filename=path.name)
            continue
        with path.open("rb") as handle:
            await message.reply_document(document=handle, filename=path.name)


def _call_openai(user_text: str) -> str:
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": OPENAI_MODEL,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": SYSTEM_PROMPT}]},
            {"role": "user", "content": [{"type": "input_text", "text": user_text}]},
        ],
    }
    response = requests.post(OPENAI_API_URL, headers=headers, json=payload, timeout=120)
    response.raise_for_status()
    data = response.json()
    text = _extract_text_from_response(data)
    if text:
        return text
    logging.warning(
        "OpenAI response had no extractable text. response_id=%s status=%s",
        data.get("id", "unknown"),
        data.get("status", "unknown"),
    )
    return "没有拿到可读文本输出，请稍后重试。"


def _extract_codex_result_from_json_stdout(stdout: str) -> tuple[str, str | None]:
    chunks: list[str] = []
    thread_id: str | None = None
    for line in stdout.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            event = json.loads(s)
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
        if not isinstance(item, dict):
            continue
        if item.get("type") != "agent_message":
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            chunks.append(text.strip())
    return "\n".join(chunks).strip(), thread_id


def _run_codex_command(cmd: list[str]) -> tuple[str, str | None]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=CODEX_TIMEOUT_SECONDS,
            check=False,
            cwd=CODEX_DEFAULT_WORKDIR,
        )
    except subprocess.TimeoutExpired:
        return f"Codex 执行超时（>{CODEX_TIMEOUT_SECONDS}秒），请拆小任务再试。", None

    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        return f"Codex 执行失败（exit={proc.returncode}）：\n{stderr[:1200] or '无错误输出'}", None

    parsed, thread_id = _extract_codex_result_from_json_stdout(proc.stdout or "")
    if parsed:
        return parsed, thread_id
    return "Codex 执行完成，但未解析到文本输出。", thread_id


def _call_codex(
    user_text: str,
    mode: str | None = None,
    session_id: str | None = None,
    image_paths: list[str] | None = None,
) -> tuple[str, str | None]:
    codex_bin = _resolve_codex_bin()
    resolved_mode = mode or CODEX_SESSION_MODE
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
        return _run_codex_command(cmd)

    if resolved_mode == "resume_last":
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
        return _run_codex_command(cmd)

    if resolved_mode == "stateless":
        cmd = [
            codex_bin,
            "exec",
            "-C",
            CODEX_DEFAULT_WORKDIR,
            "--skip-git-repo-check",
            "--ephemeral",
            "--json",
            *image_args,
            user_text,
        ]
        return _run_codex_command(cmd)

    cmd = [
        codex_bin,
        "exec",
        "-C",
        CODEX_DEFAULT_WORKDIR,
        "--skip-git-repo-check",
        "--json",
        *image_args,
        user_text,
    ]
    return _run_codex_command(cmd)


async def _reply_long_text(update: Update, text: str) -> None:
    max_len = 3500
    if len(text) <= max_len:
        await update.effective_message.reply_text(text)
        return
    for i in range(0, len(text), max_len):
        chunk = text[i : i + max_len]
        await update.effective_message.reply_text(chunk)


async def _run_backend_for_message(
    update: Update,
    user_text: str,
    forced_mode: str | None = None,
    image_paths: list[str] | None = None,
) -> tuple[str, str | None]:
    loop = asyncio.get_running_loop()
    if DEFAULT_BACKEND == "codex":
        chat_id = update.effective_chat.id if update.effective_chat else None
        if chat_id is None:
            raise RuntimeError("No Telegram chat available for Codex routing")
        user_id = update.effective_user.id if update.effective_user else None
        payload = await loop.run_in_executor(
            None,
            _route_to_codex_os,
            chat_id,
            user_id,
            user_text,
            forced_mode or CODEX_SESSION_MODE,
            image_paths,
        )
        if not payload.get("ok"):
            raise RuntimeError(str(payload.get("error") or "Codex routing failed"))
        return str(payload.get("reply") or ""), payload.get("thread_id")
    reply = await loop.run_in_executor(None, _call_openai, user_text)
    return reply, None


def _run_linear_work_os_command(chat_id: int, text: str, command: str) -> dict[str, object]:
    script = Path(LINEAR_WORK_OS_SCRIPT).expanduser()
    if not script.exists():
        return {"handled": False}
    proc = subprocess.run(
        [LINEAR_WORK_OS_PYTHON, str(script), command, "--chat-id", str(chat_id), "--text", text],
        capture_output=True,
        text=True,
        cwd=str(AI_ROOT),
    )
    if proc.returncode != 0:
        logging.warning("linear-work-os %s failed: %s", command, proc.stderr or proc.stdout)
        return {"handled": False}
    raw = proc.stdout.strip()
    if not raw:
        return {"handled": False}
    try:
        payload = json.loads(raw.splitlines()[-1])
    except json.JSONDecodeError:
        logging.warning("linear-work-os returned non-json payload: %s", raw)
        return {"handled": False}
    if not isinstance(payload, dict):
        return {"handled": False}
    return payload


def _run_linear_work_os(chat_id: int, text: str) -> dict[str, object]:
    return telegram_caps.route_to_task(
        chat_id=chat_id,
        text=text,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )


def _run_obsidian_clip_os(chat_id: int | None, user_id: int | None, text: str) -> dict[str, object]:
    if not telegram_caps.looks_like_obsidian_clip_request(text):
        return {"handled": False}
    result = telegram_caps.clip_url_to_obsidian(
        chat_id=chat_id,
        user_id=user_id,
        text=text,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )
    if result.get("error"):
        return {
            "handled": True,
            "reply": str(result.get("message_for_user") or f"Obsidian 剪藏失败：{result['error']}"),
        }
    return {
        "handled": True,
        "reply": str(result.get("message_for_user") or "已完成剪藏。"),
    }


def _route_to_codex_os(
    chat_id: int,
    user_id: int | None,
    text: str,
    mode: str | None,
    image_paths: list[str] | None = None,
) -> dict[str, object]:
    return telegram_caps.route_to_codex(
        chat_id=chat_id,
        user_id=user_id,
        text=text,
        mode=mode,
        image_paths=image_paths,
        instance_slug=INSTANCE_SLUG,
        ai_root=AI_ROOT,
        env_file=ENV_FILE,
    )


async def _handle_write_confirmation_gate(update: Update, user_text: str) -> tuple[bool, str | None]:
    """Return (handled, forced_mode). forced_mode is 'stateless' after user confirms."""
    if not WRITE_CONFIRM_ENABLED or DEFAULT_BACKEND != "codex":
        return False, None
    chat = update.effective_chat
    if not chat:
        return False, None
    chat_id = chat.id

    # Pending decision: only accept yes/no.
    if chat_id in PENDING_WRITE_REQUESTS:
        if _is_yes(user_text):
            await update.effective_message.reply_text(WRITE_CONFIRM_ACCEPT_TEXT)
            return True, "stateless"
        if _is_no(user_text):
            PENDING_WRITE_REQUESTS.pop(chat_id, None)
            await update.effective_message.reply_text("已取消本次写入请求。")
            return True, None
        await update.effective_message.reply_text("请回复“是”或“否”。")
        return True, None

    # New write-like request: ask for confirmation first.
    if _looks_like_write_request(user_text):
        PENDING_WRITE_REQUESTS[chat_id] = user_text
        await update.effective_message.reply_text(WRITE_CONFIRM_PROMPT)
        return True, None
    return False, None


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    await update.effective_message.reply_text(
        "已连接。直接发消息给我，我会调用 OpenAI 并回复到 Telegram。"
    )


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    await update.effective_message.reply_text(
        "/start - 初始化\n/help - 帮助\n/codex <问题> - 继续当前 Telegram 已绑定 thread；若未绑定则续接最近 Codex 会话\n/codexnew <问题> - 新建一个可追踪 Codex thread，并把当前 Telegram chat 绑定到它\n/backend - 查看默认后端和当前绑定 thread\n\n直接发送文本即可对话。"
    )


async def backend_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    chat_id = update.effective_chat.id if update.effective_chat else None
    bound_thread = _get_bound_thread_id(chat_id)
    bound_text = bound_thread or "未绑定，当前会续接最近会话"
    await update.effective_message.reply_text(
        f"当前默认后端：{DEFAULT_BACKEND}\nCodex 会话策略：{CODEX_SESSION_MODE}\n当前 Telegram 绑定 thread：{bound_text}\n/codex 可随时强制走 Codex CLI。"
    )


async def codex_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    user_text = " ".join(context.args).strip()
    if not user_text:
        await update.effective_message.reply_text("用法：/codex 你的问题")
        return
    if _looks_like_obsidian_clip_request(user_text):
        if QUICK_ACK_ENABLED:
            await update.effective_message.reply_text("Robin，收到，我正在用 Obsidian 保存这个链接。")
        await update.effective_message.chat.send_action("typing")
        loop = asyncio.get_running_loop()
        chat_id = update.effective_chat.id if update.effective_chat else None
        user_id = update.effective_user.id if update.effective_user else None
        payload = await loop.run_in_executor(None, _run_obsidian_clip_os, chat_id, user_id, user_text)
        await update.effective_message.reply_text(str(payload.get("reply") or "已完成剪藏。"))
        return
    if QUICK_ACK_ENABLED:
        await update.effective_message.reply_text(QUICK_ACK_TEXT)
    await update.effective_message.chat.send_action("typing")
    loop = asyncio.get_running_loop()
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None:
        await update.effective_message.reply_text("调用失败，请稍后重试。")
        return
    user_id = update.effective_user.id if update.effective_user else None
    payload = await loop.run_in_executor(None, _route_to_codex_os, chat_id, user_id, user_text, CODEX_SESSION_MODE, None)
    if not payload.get("ok"):
        await update.effective_message.reply_text(str(payload.get("error") or "调用失败，请稍后重试。"))
        return
    await _send_reply_with_attachments(update, str(payload.get("reply") or ""))


async def codexnew_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    user_text = " ".join(context.args).strip()
    if not user_text:
        await update.effective_message.reply_text("用法：/codexnew 你的问题")
        return
    if _looks_like_obsidian_clip_request(user_text):
        if QUICK_ACK_ENABLED:
            await update.effective_message.reply_text("Robin，收到，我正在用 Obsidian 保存这个链接。")
        await update.effective_message.chat.send_action("typing")
        loop = asyncio.get_running_loop()
        chat_id = update.effective_chat.id if update.effective_chat else None
        user_id = update.effective_user.id if update.effective_user else None
        payload = await loop.run_in_executor(None, _run_obsidian_clip_os, chat_id, user_id, user_text)
        await update.effective_message.reply_text(str(payload.get("reply") or "已完成剪藏。"))
        return
    if QUICK_ACK_ENABLED:
        await update.effective_message.reply_text(QUICK_ACK_TEXT)
    await update.effective_message.chat.send_action("typing")
    loop = asyncio.get_running_loop()
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None:
        await update.effective_message.reply_text("调用失败，请稍后重试。")
        return
    user_id = update.effective_user.id if update.effective_user else None
    payload = await loop.run_in_executor(None, _route_to_codex_os, chat_id, user_id, user_text, "new_thread", None)
    if not payload.get("ok"):
        await update.effective_message.reply_text(str(payload.get("error") or "调用失败，请稍后重试。"))
        return
    await _send_reply_with_attachments(update, str(payload.get("reply") or ""))
    thread_id = payload.get("bound_thread_id") or payload.get("thread_id")
    if thread_id:
        await update.effective_message.reply_text(
            f"已新建可追踪 Codex thread：`{thread_id}`\n后续直接发消息，默认会继续这个 thread。",
            parse_mode="Markdown",
        )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return

    user_text = (update.effective_message.text or "").strip()
    if not user_text:
        return

    if LINEAR_WORK_OS_ENABLED and update.effective_chat is not None:
        loop = asyncio.get_running_loop()
        payload = await loop.run_in_executor(None, _run_linear_work_os, update.effective_chat.id, user_text)
        if payload.get("handled"):
            reply = str(payload.get("reply") or "已记录。")
            await update.effective_message.reply_text(reply)
            return

    if _looks_like_obsidian_clip_request(user_text):
        if QUICK_ACK_ENABLED:
            await update.effective_message.reply_text("Robin，收到，我正在用 Obsidian 保存这个链接。")
        await update.effective_message.chat.send_action("typing")
        loop = asyncio.get_running_loop()
        chat_id = update.effective_chat.id if update.effective_chat else None
        user_id = update.effective_user.id if update.effective_user else None
        payload = await loop.run_in_executor(None, _run_obsidian_clip_os, chat_id, user_id, user_text)
        if payload.get("handled"):
            await update.effective_message.reply_text(str(payload.get("reply") or "已完成剪藏。"))
            return

    handled, forced_mode = await _handle_write_confirmation_gate(update, user_text)
    if handled and forced_mode is None:
        return

    # If user confirmed write mode, run the original pending request.
    if forced_mode == "stateless":
        chat_id = update.effective_chat.id if update.effective_chat else None
        if chat_id is None:
            await update.effective_message.reply_text("调用失败，请稍后重试。")
            return
        pending_request = PENDING_WRITE_REQUESTS.pop(chat_id, "")
        if not pending_request:
            await update.effective_message.reply_text("未找到待处理的写入请求，请重试。")
            return
        user_text = pending_request

    if QUICK_ACK_ENABLED:
        await update.effective_message.reply_text(QUICK_ACK_TEXT)
    await update.effective_message.chat.send_action("typing")
    try:
        reply, _ = await _run_backend_for_message(update, user_text, forced_mode=forced_mode)
    except requests.HTTPError as exc:
        logging.exception("OpenAI HTTP error")
        await update.effective_message.reply_text(
            f"OpenAI 接口错误：{exc.response.status_code if exc.response else 'unknown'}"
        )
        return
    except Exception:
        logging.exception("Backend call failed")
        await update.effective_message.reply_text("调用失败，请稍后重试。")
        return

    await _send_reply_with_attachments(update, reply)


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    message = update.effective_message
    if message is None or not message.photo:
        return

    largest = message.photo[-1]
    suffix = ".jpg"
    if largest.file_unique_id:
        suffix = ".jpg"
    image_path = await _download_telegram_file(update, largest.file_id, f"telegram-photo{suffix}")
    caption = (message.caption or "").strip()
    prompt = (
        "用户通过 Telegram 发来了一张图片。\n"
        f"图片路径：{image_path}\n"
        f"图片说明：{caption or '无'}\n"
        "请结合这张图片和说明回答用户。如果需要引用图片，请直接基于这张本地图片处理。"
    )

    if QUICK_ACK_ENABLED:
        await message.reply_text(QUICK_ACK_TEXT)
    await message.chat.send_action("upload_photo")
    try:
        reply, _ = await _run_backend_for_message(update, prompt, image_paths=[str(image_path)])
    except requests.HTTPError as exc:
        logging.exception("OpenAI HTTP error")
        await message.reply_text(f"OpenAI 接口错误：{exc.response.status_code if exc.response else 'unknown'}")
        return
    except Exception:
        logging.exception("Backend call failed")
        await message.reply_text("调用失败，请稍后重试。")
        return

    await _send_reply_with_attachments(update, reply)


async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await update.effective_message.reply_text("无权限使用此机器人。")
        return
    message = update.effective_message
    document = message.document if message else None
    if message is None or document is None:
        return

    guessed_suffix = Path(document.file_name or "").suffix
    if not guessed_suffix:
        guessed_suffix = mimetypes.guess_extension(document.mime_type or "") or ".bin"
    original_name = document.file_name or f"telegram-document{guessed_suffix}"
    document_path = await _download_telegram_file(update, document.file_id, original_name)
    caption = (message.caption or "").strip()
    prompt = (
        "用户通过 Telegram 发来了一个文件。\n"
        f"文件路径：{document_path}\n"
        f"原始文件名：{original_name}\n"
        f"MIME 类型：{document.mime_type or 'unknown'}\n"
        f"附带说明：{caption or '无'}\n"
        "请根据这个文件路径处理用户请求；如果你需要读取它，请直接使用本地路径。"
    )

    if QUICK_ACK_ENABLED:
        await message.reply_text(QUICK_ACK_TEXT)
    await message.chat.send_action("upload_document")
    try:
        reply, _ = await _run_backend_for_message(update, prompt)
    except requests.HTTPError as exc:
        logging.exception("OpenAI HTTP error")
        await message.reply_text(f"OpenAI 接口错误：{exc.response.status_code if exc.response else 'unknown'}")
        return
    except Exception:
        logging.exception("Backend call failed")
        await message.reply_text("调用失败，请稍后重试。")
        return

    await _send_reply_with_attachments(update, reply)


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
        level=logging.INFO,
    )
    _validate_env()
    logging.info("Starting Telegram bot instance=%s env=%s", INSTANCE_SLUG, ENV_FILE)

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("help", help_handler))
    app.add_handler(CommandHandler("backend", backend_handler))
    app.add_handler(CommandHandler("codex", codex_handler))
    app.add_handler(CommandHandler("codexnew", codexnew_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))

    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()

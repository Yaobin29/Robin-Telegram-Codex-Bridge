#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


SERVICE_ROOT = Path(__file__).resolve().parent
ENV_FILE = SERVICE_ROOT / ".env"
CHAT_BINDINGS = SERVICE_ROOT / "chat_session_bindings.json"


def _normalize_instance_slug(raw_value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in (raw_value or "primary").strip()).strip("-._")
    return cleaned or "primary"


def _resolve_env_file(instance_slug: str, explicit_env_file: str = "") -> Path:
    if explicit_env_file.strip():
        return Path(explicit_env_file).expanduser()
    ai_root = Path(os.getenv("ROBIN_AI_ROOT", str(SERVICE_ROOT.parents[1]))).expanduser()
    local_secrets_root = Path(os.getenv("ROBIN_LOCAL_SECRETS_ROOT", str(ai_root / "local-secrets"))).expanduser()
    local_secrets_env = local_secrets_root / "telegram" / f"bot-{instance_slug}.env"
    if local_secrets_env.exists():
        return local_secrets_env
    return ENV_FILE


def _chat_bindings_path(instance_slug: str) -> Path:
    if instance_slug == "primary":
        return CHAT_BINDINGS
    return SERVICE_ROOT / f"chat_session_bindings.{instance_slug}.json"


def _load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _default_chat_id(bindings_path: Path) -> str | None:
    if bindings_path.exists():
        try:
            data = json.loads(bindings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        if isinstance(data, dict) and data:
            return str(next(iter(data.keys())))
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a proactive Telegram bot message.")
    parser.add_argument("--text", required=True)
    parser.add_argument("--chat-id")
    parser.add_argument("--instance", default=os.getenv("ROBIN_TELEGRAM_BOT_INSTANCE", "primary"))
    parser.add_argument("--env-file", default=os.getenv("ROBIN_TELEGRAM_BOT_ENV_FILE", ""))
    args = parser.parse_args()

    instance_slug = _normalize_instance_slug(args.instance)
    env_file = _resolve_env_file(instance_slug, args.env_file)
    env = _load_env(env_file)
    token = env.get("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    bindings_path = _chat_bindings_path(instance_slug)
    chat_id = args.chat_id or env.get("TELEGRAM_DEFAULT_CHAT_ID") or _default_chat_id(bindings_path)
    if not token:
        raise SystemExit(f"TELEGRAM_BOT_TOKEN missing for instance '{instance_slug}'")
    if not chat_id:
        raise SystemExit(f"chat id missing for instance '{instance_slug}'")

    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": args.text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        message = exc.read().decode("utf-8", errors="ignore")
        raise SystemExit(message) from exc

    if not body.get("ok"):
        raise SystemExit(json.dumps(body, ensure_ascii=False))
    print(json.dumps({"ok": True, "chat_id": str(chat_id), "instance": instance_slug}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

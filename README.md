# Robin-Telegram-Codex-Bridge

Use Telegram as a lightweight remote entrypoint for Codex.

This repository packages the pieces needed to help someone connect Telegram to a local Codex workflow:

- a Codex plugin shell under `plugin/`
- an MCP server under `services/telegram-channel-mcp/`
- a Telegram bot runtime under `services/telegram-openai-bot/`
- optional watcher scripts under `services/telegram-toggle-watcher/`
- example env files under `examples/`

## What it enables

- turn the Telegram relay on and off from Codex tools
- send Telegram messages from local automation
- bind a Telegram chat to a persistent Codex thread
- route Telegram text into Codex
- reuse Telegram as a transport layer instead of editing bot internals for every skill

## Repository layout

- `plugin/`: `.codex-plugin` metadata and the MCP declaration consumed by Codex
- `services/telegram-channel-mcp/`: shared MCP tool server
- `services/telegram-openai-bot/`: Telegram polling and reply runtime
- `services/telegram-toggle-watcher/`: optional local watcher
- `scripts/telegram_channel.sh`: simple local control script
- `examples/`: safe config templates
- `docs/minimal-install.md`: short install checklist

## Minimal setup

1. Clone this repository to your machine.
2. Create a Python virtual environment in `services/telegram-openai-bot/`.
3. Install dependencies from `services/telegram-openai-bot/requirements.txt`.
4. Copy `services/telegram-openai-bot/.env.example` or `examples/bot-primary.env.example` into your local secret location.
5. Fill in:
   - `TELEGRAM_BOT_TOKEN`
   - `OPENAI_API_KEY`
   - `ALLOWED_TELEGRAM_USER_IDS`
   - `CODEX_DEFAULT_WORKDIR`
6. Start the bot:

```bash
cd services/telegram-openai-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python bot.py --instance primary --env-file .env
```

7. Start the MCP server:

```bash
cd services/telegram-channel-mcp
python3 telegram_channel_mcp_server.py
```

8. Point Codex at `http://127.0.0.1:3326/mcp`.

## Notes

- This repo intentionally excludes live tokens, real bindings, and local logs.
- Some scripts assume a Robin-style workspace layout rooted at `ROBIN_AI_ROOT`.
- If your layout differs, set the relevant environment variables instead of editing code first.

# telegram-channel-mcp

Implementation layer for the Telegram plugin foundation.

This service exposes the shared Telegram MCP tools. The product-facing plugin wrapper lives under `plugin/`, while this directory holds the actual MCP server.

## Server

- Wrapper: `services/telegram-channel-mcp/run_telegram_channel_mcp.sh`
- Script: `services/telegram-channel-mcp/telegram_channel_mcp_server.py`
- Control script: `scripts/telegram_channel.sh`
- Python runtime: set `ROBIN_TELEGRAM_MCP_PYTHON` if you do not want the default interpreter

## Tools

- `telegram_channel_health`
- `telegram_channel_status`
- `telegram_channel_on`
- `telegram_channel_off`
- `telegram_channel_restart`
- `telegram_send_message`
- `telegram_get_chat_binding`
- `telegram_set_chat_binding`
- `telegram_clip_url_to_obsidian`
- `telegram_route_to_codex`
- `telegram_route_to_task`
- `telegram_channel_logs`
- `telegram_channel_setup`
- `telegram_channel_auto_on`
- `telegram_channel_auto_off`

Tool groups:

- `channel control`: status, on, off, restart, logs, setup, auto-on, auto-off
- `telegram capability`: send_message, get/set_chat_binding, clip_url_to_obsidian, route_to_codex, route_to_task

## Lifecycle

This MCP server now owns the Telegram bot lifecycle and acts as the Telegram plugin capability server:

- when `telegram_channel` is enabled in Codex Settings, the MCP server starts the Telegram bot and keeps it alive
- when `telegram_channel` is disabled, the MCP server exits and stops the Telegram bot

To avoid conflicting ownership, the old `launchd` auto-start path should stay disabled.

## Codex config entry

```toml
[mcp_servers.telegram_channel]
url = "http://127.0.0.1:3326/mcp"
```

After editing `~/.codex/config.toml`, restart Codex so the MCP server appears in the custom servers list.

## Layer split

- `plugin/`: plugin shell and product metadata
- `services/telegram-channel-mcp/`: shared MCP tools
- `services/telegram-openai-bot/`: Telegram transport runtime
- `scripts/telegram_channel.sh`: operator control script

## Verification

```bash
python3 "$ROBIN_AI_ROOT/06-services/service_doctor.py"
python3 "$ROBIN_AI_ROOT/06-services/service_doctor.py" --smoke
```

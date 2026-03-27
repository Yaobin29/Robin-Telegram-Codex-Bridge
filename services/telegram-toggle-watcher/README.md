# telegram-toggle-watcher

Watcher service that maps Codex Settings -> MCP server toggle state for `telegram_channel`
to the actual Telegram bot runtime state.

- `telegram_channel.enabled != false` -> Telegram bot should run
- `telegram_channel.enabled = false` -> Telegram bot should stop

This exists because the Codex MCP Settings toggle does not guarantee a long-lived stdio
server process by itself, so a dedicated watcher is the stable bridge between the UI switch
and the Telegram polling bot.

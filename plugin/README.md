# Telegram Plugin Shell

This folder is the Codex plugin wrapper for the Telegram integration in this repo.

It does three things:

1. declares the Telegram MCP dependency via `.mcp.json`
2. exposes product metadata through `.codex-plugin/plugin.json`
3. gives Codex a stable plugin home while the runtime lives under `services/`

If you want the full install flow, start from the repository root README instead of this file.

# Telegram Channel Switch: Minimal Install

## What To Copy

Copy these two folders to the recipient machine:

1. `telegram-channel-switch/`
2. `telegram-openai-bot-template/`

Recommended destinations:

- skill: `~/.codex/skills/telegram-channel-switch`
- service: `<their Robin_AIagent>/06-services/telegram-openai-bot`

## Minimum Steps

1. Install the skill into `~/.codex/skills/telegram-channel-switch`.
2. Copy `telegram-openai-bot-template` to `06-services/telegram-openai-bot`.
3. In the service folder, run:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

4. Edit `.env` and fill:

- `TELEGRAM_BOT_TOKEN`
- `OPENAI_API_KEY`
- `ALLOWED_TELEGRAM_USER_IDS`
- `CODEX_DEFAULT_WORKDIR`

5. From the recipient Robin workspace, verify:

```bash
bash ~/.codex/skills/telegram-channel-switch/scripts/telegram_channel.sh setup
```

6. Start the channel:

```bash
bash ~/.codex/skills/telegram-channel-switch/scripts/telegram_channel.sh on
```

7. In Telegram, open the bot and send `/start`.

## Optional Auto-Start

If the recipient wants background startup on login:

```bash
bash ~/.codex/skills/telegram-channel-switch/scripts/telegram_channel.sh auto-on
```

If `launchd` is unreliable on that machine, use manual mode with `on` / `off` instead.

## Never Share

Do not distribute:

- live `.env`
- real Telegram bot token
- real OpenAI API key
- personal allowlist IDs unless the recipient is the same owner

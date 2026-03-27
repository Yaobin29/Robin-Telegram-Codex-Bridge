# Telegram 远程控制 Bot（OpenAI + Codex CLI）

这个目录现在是 Telegram 体系里的 `transport runtime` 层。

职责边界：
- 负责 Telegram 收发、鉴权、命令入口、chat/session/thread 绑定、回复发送
- 通过共享 capability 模块调用业务动作
- 不再作为 Telegram 业务能力的唯一实现层

当前分层：
- `plugins/telegram`：正式 plugin 壳层
- `06-services/telegram-channel-mcp`：通用 Telegram MCP tools
- `06-services/telegram-openai-bot`：bot transport runtime
- `06-services/telegram-openai-bot/telegram_capabilities.py`：共享 Telegram capability 模块

这个工程实现：
- 你在 Telegram 给 Bot 发消息
- Bot 可调用 OpenAI Responses API 或本机 Codex CLI
- 把回复发回 Telegram

## 1) 前置条件

- macOS/Linux 上有 `python3`（建议 3.10+）
- 你已从 [@BotFather](https://t.me/BotFather) 创建 Telegram Bot 并拿到 `TELEGRAM_BOT_TOKEN`
- 你有可用的 `OPENAI_API_KEY`（当默认后端是 `openai` 时必需）
- 本机可执行 `codex` 命令（当使用 `/codex` 或默认后端是 `codex` 时必需）

## 2) 安装

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

推荐不要再把真实密钥留在服务目录。改为在 `local-secrets/telegram/` 下创建实例配置：

```bash
mkdir -p "$ROBIN_AI_ROOT/local-secrets/telegram"
cp .env.example "$ROBIN_AI_ROOT/local-secrets/telegram/bot-primary.env"
```

编辑 `bot-primary.env`，填写至少这两项：
- `TELEGRAM_BOT_TOKEN=...`
- `OPENAI_API_KEY=...`（若用 OpenAI 后端）

建议填写白名单（更安全）：
- `ALLOWED_TELEGRAM_USER_IDS=你的数字ID`

后端配置（可选）：
- `DEFAULT_BACKEND=codex`（推荐；普通消息默认走 Codex）
- `CODEX_BIN=/Applications/Codex.app/Contents/Resources/codex`
- `CODEX_DEFAULT_WORKDIR=$ROBIN_AI_ROOT/..`
- `CODEX_SESSION_MODE=resume_last` 或 `stateless`
- `CODEX_TIMEOUT_SECONDS=420`

## 3) 如何获得你的 Telegram 数字 ID

- 在 Telegram 搜索 `@userinfobot`
- 给它发送任意消息，它会返回你的 `Id`
- 把这个数字填进 `bot-primary.env` 的 `ALLOWED_TELEGRAM_USER_IDS`

## 4) 运行

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
source .venv/bin/activate
python bot.py --instance primary --env-file "$ROBIN_AI_ROOT/local-secrets/telegram/bot-primary.env"
```

看到 `Application started` 类似日志后，在 Telegram 中打开你的 bot，发送 `/start` 测试。

命令：
- `/codex 你的问题`：优先继续当前 Telegram chat 已绑定的 Codex thread；若未绑定，则按 `CODEX_SESSION_MODE` 续接最近会话
- `/codexnew 你的问题`：新建一个可追踪的 Codex thread，并把当前 Telegram chat 绑定到这个 thread
- `/backend`：查看默认后端
- 普通文本：走 `DEFAULT_BACKEND` 指定后端

说明：
- `resume_last` 会续接当前机器上最近一次 Codex 会话，是最接近“桌面 App 当前上下文”的模式。
- `/codexnew` 创建的是持久 thread，bot 会把 `thread_id` 记录到本地，后续普通消息会继续这个 thread。
- 由于 Codex Desktop App 没有公开“指定某个打开标签页”的远程 API，无法 100% 锁定你肉眼正在看的那一页；但持久 thread 会写入本机 Codex session 索引，具备可追踪性。

Linear Work OS 轻交互：
- 普通文本 `done` / `完成`：标记当前 `NOW` 任务本地完成并触发一次轻量对账
- 普通文本 `sent` / `已发`：为当前 `NOW` 任务记录“邮件已发”结果证据
- 普通文本 `meeting over` / `会议结束`：为当前 `NOW` 任务记录“会议已完成”结果证据
- 普通文本 `brief` / `晨报`：返回当天线性执行流摘要
- 普通文本 `close` / `晚报`：返回收尾对账摘要

这些轻交互默认调用：
- `04-tools-efficiency/task-management/scripts/linear_work_os.py`

当前 `Linear Work OS` 推荐按 `Dida-first` 使用：
- `plan-day` 会优先从 Dida 拉任务和日程
- 若 live Dida pull 失败，会回退到本地 `dida_snapshot_path`
- Telegram 的 `done` / `sent` / `meeting over` 会优先作用于当前 Dida-backed `NOW` 任务

如果你想关闭这层路由，可在 `.env` 中设置：
- `LINEAR_WORK_OS_ENABLED=false`

## 5) 常见问题

- 报错 `Missing required env vars`：说明 `.env` 没填完整。
- 收不到消息：确认你已先在 Telegram 点过 `Start`，并且 token 正确。
- 提示“无权限使用此机器人”：你的 Telegram ID 不在白名单里。

## 6) macOS 开机自启（LaunchAgent）

项目内已提供：
- `launchd/com.wyb.telegram-codex-bot.plist`
- `install_launch_agent.sh`
- `uninstall_launch_agent.sh`

安装并立即启动：

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
./install_launch_agent.sh primary "$ROBIN_AI_ROOT/local-secrets/telegram/bot-primary.env"
```

查看状态：

```bash
launchctl print "gui/$(id -u)/com.wyb.telegram-codex-bot" | head -n 40
```

查看日志：

```bash
tail -n 80 "$ROBIN_AI_ROOT/../Robin_AIagent/logs/telegram-codex-bot.stdout.log"
tail -n 80 "$ROBIN_AI_ROOT/../Robin_AIagent/logs/telegram-codex-bot.stderr.log"
```

卸载：

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
./uninstall_launch_agent.sh primary
```

## 7) 第二个独立 Bot 对话框

如果你想在 Telegram 里看到第二个独立 agent，对应做法是新建第二个 BotFather bot，然后为它准备第二份实例配置：

```bash
mkdir -p "$ROBIN_AI_ROOT/local-secrets/telegram"
cp .env.example "$ROBIN_AI_ROOT/local-secrets/telegram/bot-second.env"
```

把第二个 bot 的 token 填进 `bot-second.env` 后，可直接手动启动：

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
./start_bot_manual.sh second "$ROBIN_AI_ROOT/local-secrets/telegram/bot-second.env"
```

或者安装成第二个开机自启实例：

```bash
cd "$ROBIN_AI_ROOT/06-services/telegram-openai-bot"
./install_launch_agent.sh second "$ROBIN_AI_ROOT/local-secrets/telegram/bot-second.env"
```

第二个实例会有独立的：
- Telegram bot 身份
- chat 绑定文件
- 日志文件
- Codex thread 绑定关系

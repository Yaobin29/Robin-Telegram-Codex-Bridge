#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest import mock
import types
import sys


MODULE_PATH = Path(__file__).with_name("bot.py")
SPEC = importlib.util.spec_from_file_location("telegram_bot", MODULE_PATH)
assert SPEC and SPEC.loader
if "telegram" not in sys.modules:
    fake_telegram = types.ModuleType("telegram")
    fake_telegram.Message = object
    fake_telegram.Update = object
    sys.modules["telegram"] = fake_telegram
if "telegram.ext" not in sys.modules:
    fake_ext = types.ModuleType("telegram.ext")
    fake_ext.Application = object
    fake_ext.CommandHandler = object
    fake_ext.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
    fake_ext.MessageHandler = object
    fake_ext.filters = types.SimpleNamespace(TEXT=object(), COMMAND=object())
    sys.modules["telegram.ext"] = fake_ext
telegram_bot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(telegram_bot)


class TelegramBotRoutingTests(unittest.TestCase):
    def test_linear_work_os_tries_query_after_reply_miss(self) -> None:
        with mock.patch.object(
            telegram_bot,
            "_run_linear_work_os_command",
            side_effect=[
                {"handled": False},
                {"handled": True, "reply": "明天计划"},
            ],
        ) as mocked:
            payload = telegram_bot._run_linear_work_os(8605182644, "我明天有什么计划")
        self.assertTrue(payload["handled"])
        self.assertEqual(payload["reply"], "明天计划")
        self.assertEqual(mocked.call_args_list[0].args[2], "telegram-reply")
        self.assertEqual(mocked.call_args_list[1].args[2], "telegram-query")


if __name__ == "__main__":
    unittest.main()

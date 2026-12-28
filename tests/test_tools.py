"""설치 도구: 자동 실행 목록을 고칠 때 다른 줄을 건드리지 않는지"""
import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from marketbot import settings, tools
from .helpers import at

OURS = 'cd "%s" && ' % settings.ROOT
TABLE = """# 가계부 백업
5 3 * * * /root/backup.sh
0 8 * * 1-5 python3 /home/user/market_bot.py --market kr >> /home/user/market_bot.log 2>&1
30 15 * * 1-5 cd /root/Market_bot/0321 && python3 market_bot.py --market us
# 0 9 * * * python3 /old/market_bot.py
"""


class Schedule(unittest.TestCase):
    def test_finds_only_running_old_lines(self):
        self.assertEqual([line[:9] for line in tools.old_lines(TABLE)], ["0 8 * * 1", "30 15 * *"])

    def test_changes_only_what_was_agreed(self):
        stop = tools.old_lines(TABLE)[:1]
        lines = tools.new_table(TABLE, stop, "/usr/bin/python3").splitlines()
        self.assertEqual(lines[1], "5 3 * * * /root/backup.sh")
        self.assertTrue(lines[2].startswith("# 새 시황 봇을 설치하면서 끔: 0 8 * * 1-5 python3"))
        self.assertTrue(lines[3].startswith("30 15"))  # 끄지 말라고 한 줄
        self.assertEqual(len([x for x in lines if OURS in x]), 2)

    def test_running_setup_twice_is_the_same(self):
        once = tools.new_table(TABLE, tools.old_lines(TABLE), "/usr/bin/python3")
        self.assertEqual(tools.old_lines(once), [])
        self.assertEqual(tools.new_table(once, [], "/usr/bin/python3"), once)

    def test_same_table_is_left_alone(self):
        table = tools.new_table("15 4 * * * /root/backup.sh", [], tools.sys.executable)
        with mock.patch.object(tools, "sh") as sh, mock.patch("builtins.print"):
            tools._schedule(settings.Settings({}), table, [])
        sh.assert_not_called()

    def test_stops_when_table_cannot_be_read(self):
        with mock.patch.object(tools, "sh", lambda *a, **kw: (False, "no crontab for root")):
            self.assertEqual(tools._crontab(), "")
        with mock.patch.object(tools, "sh", lambda *a, **kw: (False, "Permission denied")), self.assertRaises(SystemExit):
            tools._crontab()

    def test_next_time(self):
        cfg = settings.Settings({})
        self.assertEqual(tools.next_time(cfg, at("2026-12-28 17:00")), "12/29(화) 08:00")
        self.assertEqual(tools.next_time(cfg, at("2026-12-31 09:00")), "1/1(금) 08:00")
        self.assertEqual(tools.next_time(cfg, at("2027-01-01 09:00")), "1/4(월) 16:00")  # 1/1 미국도 쉬어서 아침 글이 없다
        self.assertEqual(tools.next_time(cfg, at("2027-11-18 09:00")), "11/18(목) 17:00")


class Setup(unittest.TestCase):
    def test_takes_keys_from_the_old_bot(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env")
            with open(path, "w", encoding="utf-8") as f:
                f.write("GEMINI_API_KEY=g\nTELEGRAM_TOKEN=t\nTELEGRAM_CHAT_ID=-100\nKR_TOPIC_ID=3\n")
            with mock.patch.object(tools, "_old_env_files", lambda old: [path]), mock.patch("builtins.input", lambda q: ""):
                env = tools._keys({}, [])
        self.assertEqual(env, {"GEMINI_API_KEY": "g", "TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "-100"})

    def chat(self, env, *updates):
        def call(token, method, payload=None, **kw):
            return {"username": "test_bot"} if method == "getMe" else updates[0]
        random = mock.Mock(SystemRandom=lambda: mock.Mock(randint=lambda a, b: 4821))
        with mock.patch.object(tools.telegram, "call", call), mock.patch.object(tools, "random", random), \
                contextlib.redirect_stdout(io.StringIO()):
            return tools._chat(env)

    def test_group_is_replaced_by_private_chat(self):
        def said(text, chat, kind="private"):
            return {"update_id": 1, "message": {"text": text, "chat": {"id": chat, "type": kind}}}
        updates = [said("/start", 5), said("4821", -7, "group"), said("1111", 6), said("4821", 42)]
        env = self.chat({"TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "-100"}, updates)
        self.assertEqual(env["TELEGRAM_CHAT_ID"], "42")
        self.assertEqual(self.chat({"TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "77"})["TELEGRAM_CHAT_ID"], "77")

    def test_env_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env")
            with mock.patch.object(tools, "ENV_FILE", path):
                tools._write_env({"GEMINI_API_KEY": "g", "TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "1", "KR_TOPIC_ID": "3"})
            self.assertEqual(settings.read_env(path), {"GEMINI_API_KEY": "g", "TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"})
            if os.name == "posix":
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
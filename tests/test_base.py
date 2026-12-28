"""설정, 저장, 통신, 텔레그램"""
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

from marketbot import net, settings, telegram
from marketbot.store import Store

TOKEN = "1234567890:" + "A" * 35  # 가짜 값


class Env(unittest.TestCase):
    def read(self, raw):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env")
            with open(path, "wb") as f:
                f.write(raw)
            return settings.read_env(path)

    def test_windows_file(self):
        raw = "\ufeffA=1\r\n# 설명\r\nexport B=\"x y\"\r\nC='z'\r\nD=w # 뒤 설명\r\n\r\n이상한 줄\r\nE=a=b\r\n".encode("utf-8")
        self.assertEqual(self.read(raw), {"A": "1", "B": "x y", "C": "z", "D": "w", "E": "a=b"})
        self.assertEqual(settings.read_env("/없는/파일"), {})

    def test_times(self):
        cfg = settings.Settings({"MORNING_TIME": "7:30", "CLOSE_TIME": "25:00"})
        self.assertEqual((cfg.morning, cfg.close), (450, 960))  # 잘못 적은 시각은 기본값 16:00

    def test_secrets_are_hidden(self):
        cfg = settings.Settings({"GEMINI_API_KEY": "AIzaTEST123", "TELEGRAM_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "-100123456"})
        text = cfg.hide("키 AIzaTEST123, https://api.telegram.org/bot%s/x, ?key=other&a=1, 방 -100123456" % TOKEN)
        for secret in ("AIzaTEST123", TOKEN, "other", "100123456"):
            self.assertNotIn(secret, text)
        self.assertNotIn("9876543210:", settings.Settings({}).hide("9876543210:" + "B" * 35))


class State(unittest.TestCase):
    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(os.path.join(d, "state"))
            s.put([1], "held", "kr")
            s.save()
            self.assertEqual(Store(s.folder).get("held", "kr"), [1])
            self.assertEqual(Store(s.folder).get("held", "us", default=[]), [])

    def test_broken_file_is_kept_aside(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "state.json"), "w") as f:
                f.write('{"held": ')
            self.assertEqual(Store(d).data, {})
            self.assertTrue([n for n in os.listdir(d) if ".broken-" in n])

    def test_readonly_never_writes(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d, readonly=True)
            s.put(1, "a")
            s.save()
            self.assertEqual(os.listdir(d), [])


class Net(unittest.TestCase):
    def fetch(self, *results, **kw):
        calls = []

        def once(*args):
            calls.append(args)
            r = results[len(calls) - 1]
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(net, "_once", once), mock.patch.object(net.time, "sleep"):
            try:
                return net.fetch("https://a.b", **kw), len(calls)
            except net.NetError as e:
                return e, len(calls)

    def test_retry(self):
        self.assertEqual(self.fetch(net.NetError("끊김"), net.NetError("붐빔", 503), b"ok"), (b"ok", 3))
        self.assertEqual(self.fetch(net.NetError("없음", 404))[1], 1)
        self.assertEqual(self.fetch(*[net.NetError("끊김")] * 3)[1], 3)

    def test_error_text_has_no_address(self):
        address = "https://api.telegram.org/bot%s/x" % TOKEN
        for problem in (OSError("끊김: " + address), urllib.error.HTTPError(address, 404, "없음 " + address, {}, None)):
            with mock.patch.object(net, "_open_plain", side_effect=problem), self.assertRaises(net.NetError) as c:
                net.fetch(address, tries=1)
            self.assertNotIn(TOKEN, str(c.exception))
            self.assertIn("api.telegram.org", str(c.exception))

    def test_many_keeps_order(self):
        def half(x):
            if x == 2:
                raise net.NetError("실패")
            return x * 10
        self.assertEqual(net.many(half, [1, 2, 3]), [10, None, 30])


class Telegram(unittest.TestCase):
    cfg = settings.Settings({"TELEGRAM_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "1"})

    def send(self, *results):
        sent = []

        def fetch(url, data=None, headers=None, **kw):
            sent.append(json.loads(data.decode("utf-8")))
            r = results[len(sent) - 1]
            if isinstance(r, Exception):
                raise r
            return json.dumps(r).encode()

        with mock.patch.object(net, "fetch", fetch):
            try:
                telegram.send(self.cfg, "<b>제목</b> A&amp;B")
            except telegram.SendError as e:
                return sent, e
        return sent, None

    def test_plain_text_when_markup_fails(self):
        bad = net.NetError("api.telegram.org: HTTP 400", 400, '{"description": "Bad Request: can\'t parse entities"}')
        sent, error = self.send(bad, {"ok": True, "result": {}})
        self.assertIsNone(error)
        self.assertEqual(sent[1]["text"], "제목 A&B")
        self.assertNotIn("parse_mode", sent[1])

    def test_failure_is_reported(self):
        sent, error = self.send(net.NetError("api.telegram.org: HTTP 403", 403, '{"description": "bot was blocked"}'))
        self.assertIn("blocked", str(error))
        self.assertEqual(len(sent), 1)
        self.assertIsNotNone(self.send({"ok": False, "description": "안 됨"})[1])


if __name__ == "__main__":
    unittest.main()
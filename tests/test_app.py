"""언제 보내고, 실패하면 어떻게 하는지"""
import logging
import tempfile
import unittest
from unittest import mock

from marketbot import app, brief, net, settings, telegram
from marketbot.store import Store
from .helpers import at

RESULT = {"mode": "중립", "dropped": [], "picks": [
    {"code": "1", "name": "가", "type": "stock", "sector": "은행", "since": "20261228", "start": 100.0, "price": 101.0, "ret": 0.01}]}


class Flow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = settings.Settings({"TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "1", "STATE_DIR": folder.name})
        logging.getLogger("marketbot").disabled = True
        self.addCleanup(setattr, logging.getLogger("marketbot"), "disabled", False)
        self.sent, self.problem, self.send_problem = [], None, None

    def make(self, slot, cfg, store, moment, force=False):
        if self.problem:
            raise self.problem
        session = moment.strftime("%Y%m%d")
        return brief.Brief("us" if slot == "morning" else "kr", session, slot, "중립", RESULT)

    def send(self, cfg, text, quiet=False):
        if self.send_problem:
            raise self.send_problem
        self.sent.append((text, quiet))

    def tick(self, when):
        with mock.patch.object(brief, "make", self.make):
            return app.tick(self.cfg, at(when), send=self.send)

    def texts(self):
        return [t for t, _ in self.sent]

    def test_once_a_day_each(self):
        for clock in ("07:50", "08:00", "08:10", "09:50", "15:50", "16:00", "16:10", "18:20"):
            self.tick("2027-01-05 " + clock)
        self.assertEqual(self.texts(), ["morning", "close"])

    def test_days_off(self):
        for day in ("2027-01-02", "2027-01-03"):  # 주말
            self.tick(day + " 08:00")
            self.tick(day + " 16:00")
        self.assertEqual(self.sent, [])
        self.tick("2026-12-31 08:00")  # 국내만 휴장: 아침 글은 소리 없이, 마감 글은 없음
        self.tick("2026-12-31 16:00")
        self.assertEqual(self.sent, [("morning", True)])

    def test_exam_day_is_one_hour_later(self):
        self.tick("2027-11-18 16:30")
        self.assertEqual(self.sent, [])
        self.tick("2027-11-18 17:00")
        self.assertEqual(self.texts(), ["close"])

    def test_retries_until_sent(self):
        self.send_problem = telegram.SendError("끊김")
        self.assertEqual(self.tick("2027-01-05 16:00"), 1)
        self.assertIsNone(Store(self.cfg.state_dir).get("held", "kr"))  # 못 보냈으면 추천도 기록하지 않는다
        self.send_problem = None
        self.assertEqual(self.tick("2027-01-05 16:10"), 0)
        self.assertEqual(self.texts(), ["close"])
        self.assertEqual(Store(self.cfg.state_dir).get("held", "kr")[0]["name"], "가")

    def test_one_alert_when_all_tries_fail(self):
        for problem, words in ((net.NetError("x"), "접속"), (brief.NotReady("x"), "휴장일이면"), (ValueError("x"), "오류")):
            self.setUp()
            self.problem = problem
            for minute in range(16 * 60, 19 * 60, 10):
                self.tick("2027-01-05 %02d:%02d" % divmod(minute, 60))
            self.assertEqual(len(self.sent), 1)
            self.assertIn(words, self.texts()[0])

    def test_nothing_new_is_silent(self):
        self.problem = brief.DayOff("x")
        for minute in range(8 * 60, 11 * 60, 10):
            self.tick("2027-01-05 %02d:%02d" % divmod(minute, 60))
        self.assertEqual(self.sent, [])

    def test_does_not_send_when_state_cannot_be_saved(self):
        with mock.patch.object(Store, "save", side_effect=OSError("디스크 가득 참")):
            with self.assertRaises(OSError):
                with mock.patch.object(brief, "make", self.make):
                    app.run("close", self.cfg, Store(self.cfg.state_dir), at("2027-01-05 16:00"), send=self.send)
        self.assertEqual(self.sent, [])

    def test_manual_send_after_start_counts(self):
        with mock.patch.object(brief, "make", self.make):
            app.run("close", self.cfg, Store(self.cfg.state_dir), at("2027-01-05 16:05"), force=True, send=self.send)
        self.tick("2027-01-05 16:10")
        self.assertEqual(self.texts(), ["close"])


if __name__ == "__main__":
    unittest.main()
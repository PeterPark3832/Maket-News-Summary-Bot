"""가짜 시세로 글 한 통을 처음부터 끝까지 만들어 본다."""
import logging
import re
import tempfile
import unittest
from datetime import date
from unittest import mock

from marketbot import advice, app, brain, brief, days, lists, message, net, news, quotes, settings, telegram
from marketbot.store import Store
from .helpers import at, walk

KR_DAY, US_DAY = date(2027, 1, 5), date(2027, 1, 4)
SECTORS = ["은행", "조선", "반도체", "통신", "건설", "운송", "바이오", "보험"]


def fail(*args, **kw):
    raise net.NetError("시험용 접속 실패")


class Whole(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = settings.Settings({"GEMINI_API_KEY": "KEY12345", "TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "1",
                                      "STATE_DIR": folder.name})
        logging.getLogger("marketbot").disabled = True
        self.addCleanup(setattr, logging.getLogger("marketbot"), "disabled", False)
        listed = [{"code": "%06d" % n, "name": "회사&%d" % n, "sector": SECTORS[n % 8]} for n in range(60)]
        self.patch(quotes, index=self.index, with_bars=self.with_bars, kr_stocks=lambda s: list(listed),
                   us_stocks=lambda: list(listed), usdkrw=lambda: walk(7, KR_DAY, 60, 0, 0.003, 1330),
                   us10y=lambda: walk(8, US_DAY, 60, 0, 0.003, 4.5, days.nyse_open), up_down=lambda: (300, 500),
                   flows=lambda day: {"외국인": -1200.0, "기관": 800.0, "개인": 400.0}, risk_notice=lambda code, today: None)
        self.patch(news, collect=lambda slot, a, b: ([news.Item("소식 <%d>" % n, "", "언론사", "https://a.b/%d" % n, b)
                                                      for n in range(5)], []))
        self.patch(brain, ask=lambda cfg, prompt, **kw: ({"headline": "시장이 조금 움직였습니다", "points": [
            {"text": "첫 번째 소식이 있었습니다", "from": ["n1"]}, {"text": "두 번째 소식이 있었습니다", "from": ["n2", "n3"]}]}, "m"))

    def patch(self, target, **values):
        for name, value in values.items():
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def index(self, name, today, need=""):
        korean = name in ("코스피", "코스닥")
        level = {"VIX": 15.0}.get(name, 5000.0)
        return walk(len(name), KR_DAY if korean else US_DAY, 170, 0.0005, 0.01, level, days.krx_open if korean else days.nyse_open)

    def with_bars(self, kind, items, today):
        korean = kind.startswith("domestic")
        return [dict(x, bars=walk(n, KR_DAY if korean else US_DAY, 170, (n % 5 - 1) / 1000.0, 0.01, 20000.0,
                                  days.krx_open if korean else days.nyse_open)) for n, x in enumerate(items)]

    def make(self, slot, when, store=None):
        b = brief.make(slot, self.cfg, store or Store(self.cfg.state_dir), at(when))
        tags = re.sub(r'</?b>|</?i>|<a href="[^"<>]*">|</a>', "", b.text)
        self.assertNotRegex(tags, r"[<>]")  # 텔레그램이 모르는 태그나 덮어쓰지 않은 부호가 없다
        self.assertLessEqual(len(message.plain(b.text)), message.LIMIT)
        self.assertNotRegex(b.text, r"None|nan|\{|\}|%s|—")
        return b

    def test_close(self):
        b = self.make("close", "2027-01-05 16:00")
        text = message.plain(b.text)
        for part in ("국내 증시 마감 1/5(화)", "시장이 조금 움직였습니다", "원/달러", "코스피 수급", "시장 판단:", "오늘 시장 소식", "추천 종목 (참고용)"):
            self.assertIn(part, text)
        self.assertEqual(len(b.result["picks"]), 5)

    def test_morning(self):
        text = message.plain(self.make("morning", "2027-01-05 08:00").text)
        for part in ("미국 증시 마감 1/4(월)", "S&P500", "VIX", "간밤 소식", "추천 종목 (참고용)", "회사&"):
            self.assertIn(part, text)

    def test_without_extras(self):
        self.patch(quotes, usdkrw=fail, us10y=fail, up_down=fail, flows=fail, risk_notice=fail)
        self.patch(news, collect=lambda slot, a, b: ([], ["연합뉴스", "매일경제"]))
        self.assertIn("받지 못한 자료: 원/달러, 투자자별 수급, 연합뉴스, 매일경제", message.plain(self.make("close", "2027-01-05 16:00").text))
        self.assertIn("받지 못한 자료: 미국 10년 금리, 원/달러", message.plain(self.make("morning", "2027-01-05 08:00").text))

    def test_ai_failure_shows_headlines(self):
        def no_answer(*args, **kw):
            raise brain.BrainError("붐빔")
        self.patch(brain, ask=no_answer)
        text = message.plain(self.make("close", "2027-01-05 16:00").text)
        self.assertIn("오늘 주요 기사", text)
        self.assertIn("소식 <0> (언론사)", text)

    def test_keeps_picks_when_quotes_are_missing(self):
        store = Store(self.cfg.state_dir)
        store.put(advice.remember(self.make("close", "2027-01-05 16:00").result), "held", "kr")
        held = store.get("held", "kr")
        self.patch(quotes, with_bars=lambda kind, items, today: [])
        b = self.make("close", "2027-01-05 16:00", store)
        self.assertIn("지난 추천을 그대로 둡니다", b.text)
        self.assertEqual([p["code"] for p in b.result["picks"]], [h["code"] for h in held])
        self.patch(quotes, kr_stocks=fail)
        self.assertIn("오늘은 추천을 건너뜁니다", self.make("close", "2027-01-05 16:00").text)

    def test_waits_for_todays_quotes(self):
        with self.assertRaises(brief.NotReady):
            self.make("close", "2027-01-06 16:00")
        with self.assertRaises(brief.NotReady):
            self.make("morning", "2027-01-06 08:00")

    def test_same_us_session_is_not_sent_twice(self):
        store = Store(self.cfg.state_dir)
        store.put("20270104", "us_session")
        with self.assertRaises(brief.DayOff):
            self.make("morning", "2027-01-05 08:00", store)

    def test_next_day_follows_up(self):
        store, sent = Store(self.cfg.state_dir), []
        app.run("close", self.cfg, store, at("2027-01-05 16:00"), send=lambda c, text, quiet: sent.append(text))
        b = self.make("close", "2027-01-05 16:00", Store(self.cfg.state_dir))
        self.assertFalse(any(p["new"] for p in b.result["picks"]))
        self.assertIn("1/5부터 +0.0%", b.text)

    def test_return_is_counted_from_the_first_day(self):
        bars = walk(1, KR_DAY)
        day = bars.days[-11]
        self.assertAlmostEqual(advice._since(bars, day), bars.close[-1] / bars.close[-11] - 1)

    def test_record_needs_five(self):
        rows = [{"type": "stock", "ret": 0.1, "bench": 0.02}] * 4
        self.assertIsNone(advice.record(rows + [{"type": "etf", "ret": 0.1, "bench": 0.0}]))
        n, up, avg, bench = advice.record(rows + [{"type": "stock", "ret": -0.1, "bench": 0.02}])
        self.assertEqual((n, up, round(avg, 3), round(bench, 3)), (5, 4, 0.06, 0.02))

    def test_lists_have_no_duplicates(self):
        for table, filler in ((lists.KR_ETFS, lists.KR_FILLER), (lists.US_ETFS, lists.US_FILLER)):
            codes = [row[0] for row in table]
            self.assertEqual(len(codes), len(set(codes)))
            self.assertIn(filler, codes)


if __name__ == "__main__":
    unittest.main()
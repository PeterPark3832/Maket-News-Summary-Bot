import json
import unittest
from unittest import mock

from marketbot import brain, net, settings
from .helpers import at
from marketbot.news import Item

ITEMS = [Item("삼성전자 2.72% 하락", "SK하이닉스는 3.74% 내렸다. 개인이 2조 1,658억원 순매도", "가", "https://a", at("2026-12-28 15:00")),
         Item("미국 반도체 규제 우려", "코스피가 107.34포인트 내렸다", "나", "https://b", at("2026-12-28 14:00"))]
LINES = ["코스피 5,139.09 (-2.05%)"]


def answer(headline, *points):
    return {"headline": headline, "points": [{"text": t, "from": f} for t, f in points]}


class Check(unittest.TestCase):
    def texts(self, *points):
        return [t for t, _ in brain.check(answer("코스피가 2.05% 내렸습니다", *points), LINES, ITEMS)[1]]

    def test_only_numbers_from_the_source(self):
        self.assertEqual(len(self.texts(("삼성전자가 2.72% 내렸습니다", ["n1"]))), 1)
        self.assertEqual(len(self.texts(("삼성전자가 2.7% 내렸습니다", ["n1"]))), 1)  # 반올림은 괜찮다
        self.assertEqual(self.texts(("삼성전자가 5.1% 내렸습니다", ["n1"])), [])  # 기사에 없는 숫자
        self.assertEqual(self.texts(("삼성전자가 2.72% 내렸습니다", ["n2"])), [])  # 다른 기사를 근거로 댐
        self.assertEqual(self.texts(("삼성전자가 많이 내렸습니다", [])), [])  # 근거 없음
        self.assertEqual(self.texts(("삼성전자가 많이 내렸습니다", ["n9", "x"])), [])

    def test_no_advice(self):
        self.assertEqual(self.texts(("지금 삼성전자를 매수하세요", ["n1"]), ("반도체주를 추천합니다", ["n2"])), [])

    def test_headline_direction(self):
        good = brain.check(answer("규제 우려로 코스피가 하락했습니다"), LINES, ITEMS, -0.0205)[0]
        wrong = brain.check(answer("규제 우려에도 코스피가 상승했습니다"), LINES, ITEMS, -0.0205)[0]
        self.assertTrue(good)
        self.assertIsNone(wrong)

    def test_broken_answers(self):
        for text in ("", "글", "[]", "{}", '{"points": 1}'):
            with self.assertRaises(brain.BrainError):
                brain.parse(text)
        self.assertEqual(brain.check({"headline": None, "points": [None, 1, {"text": None, "from": 3}]}, LINES, ITEMS), (None, []))


class Ask(unittest.TestCase):
    cfg = settings.Settings({"GEMINI_API_KEY": "SECRET-KEY-123"})

    def ask(self, *results):
        calls = []

        def post(url, body, headers, **kw):
            calls.append((url, headers))
            r = results[len(calls) - 1]
            if isinstance(r, Exception):
                raise r
            return {"candidates": [{"content": {"parts": [{"text": "생각", "thought": True}, {"text": r}]}}]}

        with mock.patch.object(net, "post_json", post):
            try:
                return brain.ask(self.cfg, "글", wait=lambda s: None), calls
            except brain.BrainError as e:
                return e, calls

    def test_key_is_not_in_the_address(self):
        (data, model), calls = self.ask(json.dumps(answer("가")))
        self.assertEqual((data["headline"], model), ("가", settings.MODEL))
        self.assertNotIn("SECRET", calls[0][0])
        self.assertEqual(calls[0][1], {"x-goog-api-key": "SECRET-KEY-123"})

    def test_busy_model_falls_back(self):
        (_, model), calls = self.ask(net.NetError("붐빔", 503), json.dumps(answer("가")))
        self.assertEqual((model, len(calls)), (settings.BACKUP_MODEL, 2))

    def test_gives_up(self):
        busy = net.NetError("붐빔", 503)
        self.assertEqual(len(self.ask(busy, busy, busy)[1]), 3)
        self.assertEqual(len(self.ask(net.NetError("거절", 403))[1]), 1)
        bad_key = net.NetError("오류", 400, '{"error": {"message": "API key not valid."}}')
        self.assertEqual(len(self.ask(bad_key)[1]), 1)


if __name__ == "__main__":
    unittest.main()
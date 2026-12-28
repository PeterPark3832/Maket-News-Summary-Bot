import unittest

from marketbot import message
from marketbot.picks import NEUTRAL, WEAK


class Words(unittest.TestCase):
    def test_money(self):
        self.assertEqual(message.money(17013), "+1조 7,013억")
        self.assertEqual(message.money(-3987.4), "-3,987억")
        self.assertEqual(message.money(20000), "+2조")
        self.assertEqual(message.money(0), "0억")

    def test_josa(self):
        self.assertEqual([message.josa(w, "은", "는") for w in ("코스피", "코스닥", "S&P500", "다우")],
                         ["코스피는", "코스닥은", "S&P500은", "다우는"])

    def test_headline(self):
        h = message.simple_headline
        self.assertEqual(h([("코스피", -0.0205), ("코스닥", 0.0006)]), "코스피는 2.05% 내렸지만 코스닥은 0.06% 올랐습니다.")
        self.assertEqual(h([("S&P500", 0.0071), ("나스닥", 0.0063)]), "S&P500은 0.71%, 나스닥은 0.63% 올랐습니다.")
        self.assertEqual(h([("코스피", 0.0001), ("코스닥", 0.01)]), "코스피는 거의 그대로였고 코스닥은 1.00% 올랐습니다.")
        self.assertEqual(h([("코스피", 0.0), ("코스닥", 0.0)]), "두 지수 모두 거의 그대로였습니다.")
        self.assertEqual(h([("코스피", 0.01)]), "코스피는 1.00% 올랐습니다.")


class Blocks(unittest.TestCase):
    def test_reason_says_stronger_only_when_true(self):
        pick = {"type": "stock", "sector": "은행", "f": {"r60": 0.05, "vol": 0.03, "foreign20": None}}
        self.assertIn("보다 강함", message.why(pick, "코스피", -0.10, {}))
        self.assertEqual(message.why(pick, "코스피", 0.20, {}), "석 달 +5% (코스피 +20%)")

    def test_every_etf_kind_has_reason(self):
        from marketbot import lists
        for _, name, kind in lists.KR_ETFS + lists.US_ETFS:
            self.assertIn(kind, message.ETF_WHY, name)

    def test_mood(self):
        view = {"label": NEUTRAL, "parts": [(-2, "가"), (1, "나"), (0, "다")]}
        self.assertEqual(message.mood_block(view, WEAK),
                         ["<b>시장 판단: 중립</b> (이전: 약세)", "• 좋은 쪽: 나", "• 나쁜 쪽: 가"])

    def test_names_cannot_break_markup(self):
        text = message.link("<A&B>", 'https://x.y/?a="1"&b=2')
        self.assertEqual(text, '<a href="https://x.y/?a=&quot;1&quot;&amp;b=2">&lt;A&amp;B&gt;</a>')
        self.assertEqual(message.plain("<b>S&amp;P</b> " + text), "S&P <A&B>")

    def test_long_message_is_cut_by_block(self):
        text = message.join([["첫 줄"], ["가" * 3000], ["나" * 3000]])
        self.assertEqual(text, "첫 줄\n\n" + "가" * 3000)
        self.assertLessEqual(len(text), message.LIMIT)


if __name__ == "__main__":
    unittest.main()
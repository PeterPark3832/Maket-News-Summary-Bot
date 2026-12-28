import unittest

from marketbot import news
from .helpers import at

RSS = """<rss><channel><title>x</title>
<item><title><![CDATA[코스피 2% 하락 &quot;규제 우려&quot;]]></title><link>https://a.b/1</link>
<description><![CDATA[<p>외국인 순매도</p>]]></description><pubDate>Mon, 28 Dec 2026 06:30:00 GMT</pubDate></item>
<item><title>날짜 없음</title><link>https://a.b/2</link></item></channel></rss>"""


def item(title, source="가", when="2026-12-28 15:00", summary=""):
    return news.Item(title, summary, source, "", at(when))


class Read(unittest.TestCase):
    def test_rss(self):
        rows = news.parse_rss(RSS, "시험")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].title, rows[0].summary), ('코스피 2% 하락 "규제 우려"', "외국인 순매도"))
        self.assertEqual(rows[0].at, at("2026-12-28 15:30"))

    def test_naver(self):
        rows = news.parse_naver([{"tit": "제목", "subcontent": "내용", "ohnm": "언론사", "dt": "20261228153000",
                                  "oid": "001", "aid": "0001"}, {"tit": "", "dt": "x"}])
        self.assertEqual([(r.source, r.url) for r in rows], [("언론사", "https://n.news.naver.com/mnews/article/001/0001")])
        self.assertEqual(news.parse_naver({"error": 1}), [])


class Pick(unittest.TestCase):
    def pick(self, items, slot="close"):
        return [i.title for i in news.pick(items, slot, at("2026-12-28 07:00"), at("2026-12-28 16:00"))]

    def test_only_today_and_relevant(self):
        got = self.pick([item("코스피 외국인 순매수에 상승"), item("코스피 어제 기사", when="2026-12-27 15:00"),
                         item("대구시, 소비진작 대책 강화"), item("비트코인 코스피 함께 상승"), item("[부고] 코스피 증시 코스닥")])
        self.assertEqual(got, ["코스피 외국인 순매수에 상승"])

    def test_same_story_once(self):
        got = self.pick([item("코스피 2% 하락 마감, 외국인 순매도"), item("코스피, 외국인 순매도에 2% 하락 마감", "나")])
        self.assertEqual(len(got), 1)

    def test_english_words_are_matched_whole(self):
        # said, airspace 속의 ai 나 federal 속의 fed 를 세지 않는다
        self.assertEqual(self.pick([item("Finland said airspace object shot down, federal officials said")], "morning"), [])
        self.assertEqual(len(self.pick([item("Stocks slip as Fed minutes loom, chipmakers fall")], "morning")), 1)

    def test_headlines_without_ai_are_varied(self):
        rows = [item("코스피 2% 하락"), item("코스피 2% 급락"), item("수출 규제 서명"), item("환율 하락"), item("증시 결산")]
        self.assertEqual([i.title for i in news.varied(rows)], ["코스피 2% 하락", "수출 규제 서명", "환율 하락"])


if __name__ == "__main__":
    unittest.main()
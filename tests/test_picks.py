import unittest

from marketbot import mood, picks
from marketbot.picks import NEUTRAL, STRONG, WEAK
from .helpers import walk


def stock(code, sector, score, rank=0.1, ok=True, gap60=0.05):
    return {"code": code, "name": code, "sector": sector, "score": score, "rank": rank, "ok": ok, "f": {"gap60": gap60}}


def etf(code, kind, score, ok=True, gap60=0.05):
    return {"code": code, "name": code, "kind": kind, "score": score, "ok": ok, "f": {"gap60": gap60}}


STOCKS = [stock(c, s, 1 - i / 10) for i, (c, s) in enumerate(
    [("A", "은행"), ("B", "은행"), ("C", "조선"), ("D", "반도체"), ("E", "통신"), ("F", "건설"), ("G", "운송")])]
ETFS = [etf("bond", "채권", 5), etf("div", "배당", 4), etf("low", "저변동", 3), etf("gold", "금", 2)]
CASH = etf("cash", "단기채", 0)


def codes(result):
    return [p["code"] for p in result[0]]


class Choose(unittest.TestCase):
    def test_counts_and_one_per_sector(self):
        self.assertEqual(codes(picks.choose(STRONG, STOCKS, ETFS, [], CASH)), ["A", "C", "D", "E", "F"])
        self.assertEqual(codes(picks.choose(NEUTRAL, STOCKS, ETFS, [], CASH)), ["A", "C", "D", "bond", "div"])
        # 배당과 저변동은 성격이 비슷해 함께 넣지 않는다
        self.assertEqual(codes(picks.choose(WEAK, STOCKS, ETFS, [], CASH)), ["A", "C", "bond", "div", "gold"])

    def test_keeps_yesterday(self):
        held = [{"code": "F", "type": "stock"}, {"code": "G", "type": "stock"}, {"code": "gold", "type": "etf"}]
        got, dropped = picks.choose(NEUTRAL, STOCKS, ETFS, held, CASH)
        self.assertEqual([p["code"] for p in got], ["F", "G", "A", "gold", "bond"])
        self.assertEqual(dropped, {})

    def test_drops_with_reason(self):
        rows = [stock("A", "은행", 1, gap60=-0.05), stock("C", "조선", 0.9, rank=0.8), stock("D", "반도체", 0.8)]
        held = [{"code": c, "type": "stock"} for c in ("A", "C", "D", "Z")]
        got, dropped = picks.choose(NEUTRAL, rows, ETFS, held, CASH)
        self.assertEqual([p["code"] for p in got if p["type"] == "stock"], ["D"])
        self.assertEqual(set(dropped), {"A", "C", "Z"})
        self.assertEqual(len(got), 5)  # 모자란 자리는 ETF로 채운다

    def test_blocked_by_notice(self):
        held = [{"code": "A", "type": "stock"}]
        got, dropped = picks.choose(STRONG, STOCKS, ETFS, held, CASH, {"A": "유상증자", "C": "횡령"})
        self.assertEqual([p["code"] for p in got], ["B", "D", "E", "F", "G"])
        self.assertIn("유상증자", dropped["A"])

    def test_filler_when_nothing_fits(self):
        got, _ = picks.choose(WEAK, [], [], [{"code": "cash", "type": "etf"}], CASH)
        self.assertEqual([p["code"] for p in got], ["cash"])


class Ranking(unittest.TestCase):
    def items(self):
        rows = [dict(code="up%d" % i, name="up%d" % i, sector="좋음", bars=walk(i, daily=0.002)) for i in range(5)]
        rows += [dict(code="dn%d" % i, name="dn%d" % i, sector="나쁨", bars=walk(50 + i, daily=-0.002)) for i in range(5)]
        return [dict(x, f=picks.features(x["bars"])) for x in rows]

    def test_rising_sector_first(self):
        ranked = picks.rank_stocks(self.items(), STRONG)
        self.assertTrue(all(x["code"].startswith("up") for x in ranked[:5]))
        self.assertFalse(any(x["ok"] for x in ranked if x["code"].startswith("dn")))

    def test_no_new_pick_when_overheated(self):
        items = self.items()
        good = next(x["code"] for x in picks.rank_stocks(items, STRONG) if x["ok"])
        for change in ({"rsi": 90}, {"gap20": 0.2}, {"r5": 0.2}, {"vol20": 0.001}, {"jump": 0.3}):
            hot = [dict(x, f=dict(x["f"], **change)) if x["code"] == good else x for x in items]
            self.assertFalse(next(x["ok"] for x in picks.rank_stocks(hot, STRONG) if x["code"] == good), change)

    def test_short_history_is_skipped(self):
        self.assertIsNone(picks.features(walk(1, count=100)))

    def test_only_defensive_etf_when_weak(self):
        f = picks.features(walk(3))
        rows = [dict(code="x", name="x", kind="업종", f=f), dict(code="y", name="y", kind="채권", f=f)]
        self.assertEqual([x["code"] for x in picks.rank_etfs(rows, WEAK)], ["y"])


class Mood(unittest.TestCase):
    def test_does_not_flip_easily(self):
        self.assertEqual([mood.settle(s, None) for s in (4, 3, 0, -3, -4)], [STRONG, NEUTRAL, NEUTRAL, NEUTRAL, WEAK])
        self.assertEqual([mood.settle(s, STRONG) for s in (3, 1, 0, -4)], [STRONG, STRONG, NEUTRAL, WEAK])
        self.assertEqual([mood.settle(s, WEAK) for s in (-3, -1, 0, 4)], [WEAK, WEAK, NEUTRAL, STRONG])

    def test_up_market_scores_higher(self):
        up, down = walk(1, daily=0.003).close, walk(1, daily=-0.003).close
        high = mood.korea(up, 0.8, 9000, None, up, 15)["score"]
        low = mood.korea(down, 0.1, -9000, None, down, 30)["score"]
        self.assertGreaterEqual(high, 4)
        self.assertLessEqual(low, -4)

    def test_missing_data_is_ignored(self):
        self.assertTrue(mood.korea(walk(1).close, None, None, None, None, None)["parts"])
        self.assertTrue(mood.usa(walk(1).close, None, None, None, None, None)["parts"])


if __name__ == "__main__":
    unittest.main()
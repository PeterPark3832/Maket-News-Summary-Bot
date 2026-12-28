"""추천 종목 고르기.

뉴스는 전혀 보지 않는다. 지수 추세, 오른 종목 비율, 변동성, 수급, 환율, 금리로
시장 상태(강세/중립/약세)를 먼저 정하고, 그 상태에 맞는 비율로 주식과 ETF를 고른다.

이 파일은 계산만 한다. 인터넷 접속도, 파일 저장도 하지 않아서 과거 데이터로 그대로
돌려 볼 수 있다.
"""
from __future__ import annotations

import math

STRONG, NEUTRAL, WEAK = "강세", "중립", "약세"

# 시장 상태별 (주식 수, ETF 수). 합은 항상 5
SLOTS = {STRONG: (5, 0), NEUTRAL: (3, 2), WEAK: (2, 3)}

# 점수 비중: 추세(3·6개월), 업종 흐름, 외국인 지분 변화, 안정성(변동이 작을수록 높음)
WEIGHTS = {
    STRONG: {"trend": 0.30, "sector": 0.45, "foreign": 0.20, "calm": 0.05},
    NEUTRAL: {"trend": 0.20, "sector": 0.35, "foreign": 0.25, "calm": 0.20},
    WEAK: {"trend": 0.10, "sector": 0.20, "foreign": 0.25, "calm": 0.45},
}

# 약세일 때 허용하는 ETF 종류 (주식 비중이 작거나 방어적인 것)
DEFENSIVE = {"채권", "금", "달러", "배당", "저변동"}
# 성격이 비슷해 함께 넣지 않는 종류
SAME_GROUP = {"저변동": "배당"}

MIN_BARS = 121

# 변동이 가장 큰 쪽 20%는 새로 추천하지 않는다
WILD_CUT = 0.20

# 이미 추천한 종목은 순위가 이 밖으로 밀릴 때만 뺀다
KEEP_RANK = 0.60


class Bars:
    """일별 시세. 날짜 오름차순."""

    def __init__(self, days, close, high=None, value=None, foreign=None):
        self.days = list(days)
        self.close = [float(x) for x in close]
        self.high = [float(x) for x in (high if high is not None else close)]
        self.value = list(value) if value is not None else None
        self.foreign = list(foreign) if foreign is not None else None

    def __len__(self):
        return len(self.close)

    def upto(self, day):
        """day(포함)까지만 잘라낸 시세"""
        n = len(self.days)
        while n and self.days[n - 1] > day:
            n -= 1
        cut = Bars(self.days[:n], self.close[:n], self.high[:n])
        cut.value = self.value[:n] if self.value else None
        cut.foreign = self.foreign[:n] if self.foreign else None
        return cut


def mean(xs):
    return sum(xs) / len(xs)


def stdev(xs):
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def change(close, n):
    """n일 전보다 얼마나 올랐나 (0.05 = 5%)"""
    return close[-1] / close[-1 - n] - 1


def daily_moves(close, n):
    part = close[-n - 1:]
    return [part[i] / part[i - 1] - 1 for i in range(1, len(part))]


def rsi(close, n=14):
    moves = daily_moves(close, n)
    up = sum(x for x in moves if x > 0)
    down = -sum(x for x in moves if x < 0)
    return 100.0 if down == 0 else 100 - 100 / (1 + up / down)


def features(bars):
    """한 종목의 최근 흐름. 상장한 지 얼마 안 됐거나 값이 이상하면 None"""
    c = bars.close
    if len(c) < MIN_BARS or min(c[-MIN_BARS:]) <= 0:
        return None
    moves60 = daily_moves(c, 60)
    f = {
        "price": c[-1],
        "day": bars.days[-1],
        "gap20": c[-1] / mean(c[-20:]) - 1,
        "gap60": c[-1] / mean(c[-60:]) - 1,
        "r5": change(c, 5),
        "r20": change(c, 20),
        "r60": change(c, 60),
        "r120": change(c, 120),
        "vol": stdev(moves60),
        "vol20": stdev(moves60[-20:]),
        "jump": max(abs(x) for x in moves60[-20:]),
        "drop": c[-1] / max(bars.high[-60:]) - 1,
        "rsi": rsi(c),
        "value": None,
        "foreign20": None,
    }
    if bars.value:
        f["value"] = mean([v or 0 for v in bars.value[-20:]])
    if bars.foreign and bars.foreign[-1] is not None and bars.foreign[-21] is not None:
        f["foreign20"] = bars.foreign[-1] - bars.foreign[-21]
    return f


def overheated(f):
    """단기간에 너무 올라 지금 새로 사기 부담스러운 상태"""
    return f["rsi"] > 75 or f["gap20"] > 0.15 or f["r5"] > 0.15


def pinned(f):
    """값이 거의 안 움직이는 종목. 공개매수처럼 가격이 정해진 경우가 많다"""
    return f["vol20"] < 0.004


def _ranks(values):
    """작은 값 0, 큰 값 1. 빈 값(None)은 가운데(0.5)"""
    known = sorted(v for v in values if v is not None)
    if len(known) < 2:
        return [0.5] * len(values)
    pos = {}
    for i, v in enumerate(known):
        pos.setdefault(v, []).append(i)
    top = len(known) - 1
    return [0.5 if v is None else mean(pos[v]) / top for v in values]


def sector_strength(items):
    """업종별 흐름: 소속 종목들의 1개월·3개월 수익률 가운데값 평균"""
    groups = {}
    for it in items:
        groups.setdefault(it["sector"], []).append(it["f"])
    out = {}
    for name, fs in groups.items():
        out[name] = (_median([f["r20"] for f in fs]) + _median([f["r60"] for f in fs])) / 2
    return out


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def rank_stocks(items, mode, min_value=0):
    """items: [{code, name, sector, f}] -> 점수를 붙여 높은 순으로 정렬.

    전 종목을 함께 놓고 순위를 매긴 다음, 새로 추천해도 되는 종목에만 ok=True 를 붙인다.
    """
    if not items:
        return []
    strength = sector_strength(items)
    fs = [it["f"] for it in items]
    trend = [(a + b) / 2 for a, b in zip(_ranks([f["r60"] for f in fs]), _ranks([f["r120"] for f in fs]))]
    sector = _ranks([strength[it["sector"]] for it in items])
    foreign = _ranks([f["foreign20"] for f in fs])
    calm = [1 - x for x in _ranks([f["vol"] for f in fs])]
    w = WEIGHTS[mode]
    out = []
    for i, it in enumerate(items):
        f = it["f"]
        score = (w["trend"] * trend[i] + w["sector"] * sector[i]
                 + w["foreign"] * foreign[i] + w["calm"] * calm[i])
        ok = (f["gap60"] > 0 and f["r60"] > 0 and not overheated(f) and not pinned(f) and f["jump"] < 0.20
              and calm[i] >= WILD_CUT and (f["value"] is None or f["value"] >= min_value))
        out.append(dict(it, score=score, ok=ok, strength=strength[it["sector"]]))
    out.sort(key=lambda x: -x["score"])
    for n, x in enumerate(out):
        x["rank"] = n / max(1, len(out) - 1)
    return out


def rank_etfs(items, mode):
    """ETF는 60일선 위에 있고 3개월 수익률이 플러스인 것만, 흐름이 좋은 순으로"""
    out = []
    for it in items:
        f = it["f"]
        if mode == WEAK and it["kind"] not in DEFENSIVE:
            continue
        ok = f["gap60"] > 0.003 and f["r60"] > 0 and f["gap20"] < 0.10 and f["r5"] < 0.10
        # 많이 흔들리는 ETF가 수익률만으로 앞서지 않게 변동성을 함께 본다
        out.append(dict(it, score=f["r60"] / (0.006 + f["vol"]), ok=ok))
    out.sort(key=lambda x: -x["score"])
    return out


def choose(mode, stocks, etfs, held, filler=None, blocked=None):
    """이번 추천 5개를 정한다.

    held: 지난번 추천 [{code, type}]. 흐름이 무너지지 않았으면 그대로 두고, 빈자리만 채운다.
    blocked: 공시 때문에 추천하지 않을 종목 {종목코드: 이유}
    돌려주는 값: (추천 목록, {뺀 종목코드: 이유})
    """
    n_stock, n_etf = SLOTS[mode]
    by_code = {x["code"]: x for x in stocks}
    etf_by_code = {x["code"]: x for x in etfs}
    dropped = {}
    blocked = blocked or {}

    keep = []
    for h in held:
        if h["type"] != "stock":
            continue
        x = by_code.get(h["code"])
        if h["code"] in blocked:
            dropped[h["code"]] = "공시 확인 필요: " + blocked[h["code"]]
        elif x is None:
            dropped[h["code"]] = "대형주 목록에서 빠짐"
        elif x["f"]["gap60"] < -0.03:
            dropped[h["code"]] = "60일 평균 아래로 내려감"
        elif x["rank"] > KEEP_RANK:
            dropped[h["code"]] = "다른 종목보다 흐름이 약해짐"
        else:
            keep.append(x)
    keep.sort(key=lambda x: -x["score"])
    for x in keep[n_stock:]:
        dropped[x["code"]] = "시장 판단이 바뀌어 주식 수를 줄임"
    picks = [dict(x, type="stock") for x in keep[:n_stock]]
    sectors = {x["sector"] for x in picks}
    for x in stocks:
        if len(picks) >= n_stock:
            break
        if x["ok"] and x["sector"] not in sectors and x["code"] not in dropped and x["code"] not in blocked:
            picks.append(dict(x, type="stock"))
            sectors.add(x["sector"])

    # 조건에 맞는 주식이 모자라면 그 자리는 ETF로 채운다
    n_etf += n_stock - len(picks)
    keep_e = []
    for h in held:
        if h["type"] != "etf":
            continue
        if filler and h["code"] == filler["code"]:
            continue  # 빈자리를 채우던 단기채. 필요하면 아래에서 다시 넣는다
        x = etf_by_code.get(h["code"])
        if x is None:
            dropped[h["code"]] = "지금 시장 상태에 맞지 않음"
        elif x["f"]["gap60"] < -0.02:
            dropped[h["code"]] = "60일 평균 아래로 내려감"
        else:
            keep_e.append(x)
    chosen, kinds = [], set()
    for x in sorted(keep_e, key=lambda x: -x["score"]) + [e for e in etfs if e["ok"]]:
        if len(chosen) >= n_etf:
            break
        group = SAME_GROUP.get(x["kind"], x["kind"])
        if group in kinds or x["code"] in dropped:
            continue
        chosen.append(dict(x, type="etf"))
        kinds.add(group)
    for x in keep_e:
        if x["code"] not in {c["code"] for c in chosen}:
            dropped[x["code"]] = "더 흐름이 좋은 ETF로 바꿈"
    if len(chosen) < n_etf and filler and filler["code"] not in {c["code"] for c in chosen}:
        chosen.append(dict(filler, type="etf"))
    codes = {x["code"] for x in picks + chosen}
    for h in held:
        if h["code"] not in codes:
            dropped.setdefault(h["code"], "다른 ETF로 자리를 채움" if h["type"] == "etf" else "조건에 맞지 않음")
    return picks + chosen, dropped

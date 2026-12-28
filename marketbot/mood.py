"""시장 상태 판단: 강세 / 중립 / 약세.

숫자 하나하나에 +/- 점수를 주고 더한다. 뉴스 제목은 쓰지 않는다.
왜 그렇게 판단했는지 메시지에 보여줄 수 있게 항목마다 짧은 설명을 함께 남긴다.
"""
from __future__ import annotations

from .message import money
from .picks import NEUTRAL, STRONG, WEAK, change, daily_moves, mean, stdev

# 합계가 이 값 이상이면 강세, -값 이하면 약세
LINE = 4


def label(score):
    return STRONG if score >= LINE else WEAK if score <= -LINE else NEUTRAL


def _pct(x):
    return "%+.1f%%" % (100 * x)


def _trend(name, close):
    """지수가 60일·120일 평균보다 위인지 아래인지 (비중 2배)"""
    a, b = close[-1] / mean(close[-60:]) - 1, close[-1] / mean(close[-120:]) - 1
    if a > 0 and b > 0:
        return 2, "%s 지수가 60일·120일 평균보다 높음" % name
    if a < 0 and b < 0:
        return -2, "%s 지수가 60일·120일 평균보다 낮음" % name
    return 0, "%s 지수가 60일 평균과 120일 평균 사이에 있음" % name


def _step(value, good, bad, text):
    """value 가 good 쪽이면 +1, bad 쪽이면 -1"""
    if value is None:
        return None
    up = value >= good if good > bad else value <= good
    down = value <= bad if good > bad else value >= bad
    return (1 if up else -1 if down else 0), text


def breadth(feats):
    """60일 평균 위에 있는 종목 비율"""
    return sum(1 for f in feats if f["gap60"] > 0) / len(feats) if feats else None


def korea(kospi, wide, foreign5, usdkrw, spx, vix):
    """kospi·usdkrw·spx: 종가 목록, wide: 60일선 위 종목 비율, foreign5: 외국인 5일 합(억원)"""
    vol = stdev(daily_moves(kospi, 20))
    parts = [
        _trend("코스피", kospi),
        _step(change(kospi, 20), 0.03, -0.03, "코스피 한 달 %s" % _pct(change(kospi, 20))),
        _step(wide, 0.6, 0.4, "대형주 %d%%가 60일 평균 위" % round(100 * (wide or 0))),
        _step(vol, 0.012, 0.020, "하루 평균 변동 %.1f%%" % (100 * vol)),
    ]
    if foreign5 is not None:
        parts.append(_step(foreign5, 5000, -5000,
                           "외국인이 5일 동안 %s %s" % (money(abs(foreign5)).lstrip("+"), "순매수" if foreign5 > 0 else "순매도")))
    if usdkrw and len(usdkrw) >= 20:
        gap = usdkrw[-1] / mean(usdkrw[-20:]) - 1
        parts.append(_step(gap, -0.01, 0.01, "원/달러가 한 달 평균보다 %.1f%% %s" % (abs(100 * gap), "높음" if gap > 0 else "낮음")))
    if spx and len(spx) >= 60:
        good = spx[-1] > mean(spx[-60:]) and (vix is None or vix < 25)
        parts.append((1 if good else -1, "미국 증시 흐름 %s" % ("양호" if good else "불안")))
    return _sum(parts)


def usa(spx, ndx, sox, wide, vix, us10y):
    parts = [
        _trend("S&P500", spx),
        _step(change(spx, 20), 0.02, -0.02, "S&P500 한 달 %s" % _pct(change(spx, 20))),
        _step(wide, 0.6, 0.4, "대형주 %d%%가 60일 평균 위" % round(100 * (wide or 0))),
        _step(vix, 16, 24, "변동성지수(VIX) %.1f" % (vix or 0)),
    ]
    if us10y and len(us10y) >= 21:
        diff = us10y[-1] - us10y[-21]
        parts.append(_step(diff, -0.25, 0.25, "10년 금리 한 달 %+.2f%%p" % diff))
    if ndx and sox:
        ups = [x[-1] > mean(x[-60:]) for x in (ndx, sox)]
        parts.append((1 if all(ups) else -1 if not any(ups) else 0,
                      "나스닥·반도체지수 %s" % ("60일 평균 위" if all(ups) else "60일 평균 아래" if not any(ups) else "방향이 엇갈림")))
    return _sum(parts)


def _sum(parts):
    parts = [p for p in parts if p]
    score = sum(p[0] for p in parts)
    return {"score": score, "label": label(score), "parts": parts}


def settle(score, previous):
    """어제까지의 판단(previous)을 쉽게 뒤집지 않는다.

    강세나 약세로 들어갈 때는 4점이 필요하고, 한번 들어가면 0점으로 돌아올 때까지 유지한다.
    """
    if previous == STRONG and score >= 1:
        return STRONG
    if previous == WEAK and score <= -1:
        return WEAK
    return label(score)

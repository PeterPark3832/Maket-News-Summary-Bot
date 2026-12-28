"""시황 글 만들기: 시세를 모아 시장을 판단하고, 추천을 정하고, 뉴스를 요약해 한 통으로 엮는다."""
from __future__ import annotations

import logging
from datetime import datetime

from . import advice, brain, days, lists, message, mood, net, news, picks, quotes

log = logging.getLogger("marketbot")


class NotReady(Exception):
    """아직 자료가 올라오지 않음. 잠시 뒤 다시 시도한다."""


class DayOff(Exception):
    """새로 끝난 장이 없어 보낼 내용이 없음."""


class Brief:
    """만든 글과, 보낸 뒤에 기억할 것들"""

    def __init__(self, market, session, text, mood_label, result):
        self.market, self.session, self.text = market, session, text
        self.mood, self.result = mood_label, result


def attempt(func, *args, name, missing=None):
    """없어도 글은 보낼 수 있는 자료. 실패하면 None 을 돌려주고, missing 이 있으면 이름을 적어 둔다."""
    try:
        return func(*args)
    except (net.NetError, KeyError, ValueError, TypeError, IndexError) as e:
        log.warning("%s 받지 못함: %s: %s", name, type(e).__name__, e)
        if missing is not None:
            missing.append(name)
        return None


def same_day_index(name, today, session, missing):
    """session 날짜까지 올라온 지수 시세. 늦으면 받지 못한 것으로 친다."""
    bars = attempt(quotes.index, name, today, session, name=name, missing=missing)
    if bars and bars.days[-1] != session:
        log.warning("%s 시세가 늦음: %s", name, bars.days[-1])
        missing.append(name)
        return None
    return bars


# ── 시장 판단과 추천 ──────────────────────────────────────


def recommend(market, store, bench, today, judge):
    """(시장 판단, 추천). judge: 60일 평균 위에 있는 대형주 비율을 받아 시장 점수를 내는 함수"""
    session = bench.days[-1]
    held = store.get("held", market, default=[])
    if market == "kr":
        kind, table = "domestic/item", lists.KR_ETFS
        sectors = store.get("sectors", default={})
        listed = attempt(quotes.kr_stocks, sectors, name="국내 종목 목록") or []
        store.put(sectors, "sectors")
    else:
        kind, table = "foreign/item", lists.US_ETFS
        listed = attempt(quotes.us_stocks, name="미국 종목 목록") or []
    funds = [{"code": c, "name": n, "kind": k} for c, n, k in table]
    stocks = [x for x in quotes.with_bars(kind, listed, today) if x["bars"].days[-1] == session]
    etfs = [x for x in quotes.with_bars(kind, funds, today) if x["bars"].days[-1] == session]

    enough = len(listed) >= 40 and len(stocks) >= 0.7 * len(listed) and len(etfs) >= 0.7 * len(funds)
    wide = mood.breadth([f for f in (picks.features(x["bars"]) for x in stocks) if f]) if enough else None
    view = judge(wide)
    view["before"] = store.get("mood", market)
    view["label"] = mood.settle(view["score"], view["before"])
    log.info("%s 시장 판단 %s (%+d점), 시세 받은 종목 %d/%d, ETF %d/%d", market, view["label"], view["score"],
             len(stocks), len(listed), len(etfs), len(funds))
    if not enough:
        return view, advice.keep_as_is(held, {x["code"]: x["bars"] for x in stocks + etfs})

    def risk(code):
        return attempt(quotes.risk_notice, code, today, name="공시")

    return view, advice.build(market, view["label"], stocks, etfs, bench, held, risk if market == "kr" else None)


# ── 뉴스 요약 ────────────────────────────────────────────


def summarize(cfg, slot, lines, items, move):
    """(한 줄 요약 또는 None, [(문장, [기사])], AI가 썼는지)"""
    if len(items) >= 3:
        try:
            data, model = brain.ask(cfg, brain.make_prompt(slot, lines, items),
                                    log=lambda text: log.warning("%s", cfg.hide(text)))
            headline, points = brain.check(data, lines, items, move)
            log.info("AI 요약: %s, 문장 %d개 중 %d개 사용%s", model, len(data["points"]), len(points),
                     "" if headline else ", 첫 줄은 쓰지 않음")
            if len(points) >= 2:
                return headline, points, True
            log.warning("AI 문장이 확인을 통과하지 못해 기사 제목으로 대신함")
        except brain.BrainError as e:
            log.warning("AI 요약 실패: %s", cfg.hide(e))
    return None, [(it.title, [it]) for it in news.varied(items)], False


# ── 국내 마감 ────────────────────────────────────────────


def close_brief(cfg, store, moment, force=False):
    """국내 장 마감 글. force 면 가장 최근에 끝난 장으로 만든다."""
    today, missing = days.last_close(moment) if force else moment.date(), []
    kospi = quotes.index("코스피", today, days.compact(today))
    session = kospi.days[-1]
    if session != days.compact(today):
        if not force:
            raise (NotReady if days.krx_open(today) else DayOff)("코스피 시세 날짜가 %s" % session)
        today = days.parse(session)
    kosdaq = same_day_index("코스닥", today, session, missing)
    fx = attempt(quotes.usdkrw, name="원/달러", missing=missing)
    flow = attempt(quotes.flows, session, name="투자자별 수급", missing=missing)
    count = attempt(quotes.up_down, name="오른 종목 수") if today == moment.date() else None
    spx = attempt(quotes.index, "S&P500", today, name="S&P500")
    vix = attempt(quotes.index, "VIX", today, name="VIX")
    past = [attempt(quotes.flows, d, name="지난 수급") for d in kospi.days[-5:-1]]
    five = sum(x["외국인"] for x in past + [flow]) if flow and all(past) else None

    view, result = recommend("kr", store, kospi, today, lambda wide: mood.korea(
        kospi.close, wide, five, fx.close if fx else None, spx.close if spx else None, vix.close[-1] if vix else None))

    pairs = [(n, b.close[-1] / b.close[-2] - 1) for n, b in (("코스피", kospi), ("코스닥", kosdaq)) if b]
    lines = [message.index_line(n, b) for n, b in (("코스피", kospi), ("코스닥", kosdaq)) if b]
    if fx:
        old = store.get("fx", kospi.days[-2])  # 어제 같은 시각에 본 환율
        store.put({session: fx.close[-1]}, "fx")
        lines.append("원/달러 %s원" % format(fx.close[-1], ",.1f")
                     + (" (%+.1f원)" % (fx.close[-1] - old) if old else ""))
    if flow:
        lines.append("코스피 수급: " + ", ".join("%s %s" % (k, message.money(flow[k])) for k in ("외국인", "기관", "개인")))
    if count:
        lines.append("코스피 오른 종목 %d개, 내린 종목 %d개" % count)

    start = datetime(today.year, today.month, today.day, 7, tzinfo=days.KST)
    items, failed = news.collect("close", start, moment)
    headline, points, by_ai = summarize(cfg, "close", lines, items, pairs[0][1])
    blocks = [
        ["<b>국내 증시 마감 %s</b>" % days.short(today), message.esc(headline or message.simple_headline(pairs))],
        [message.esc(x) for x in lines],
        message.mood_block(view, view["before"]),
        message.news_block("오늘 시장 소식" if by_ai else "오늘 주요 기사", points),
        message.picks_block(result, "kr"),
        message.record_block(records(store, result)) if today.weekday() == 4 else [],
        message.events_block(days.events(moment)),
        notes(missing + failed, moment),
    ]
    return Brief("kr", session, message.join(blocks), view["label"], result)


# ── 미국 마감 (한국 아침) ─────────────────────────────────


def morning_brief(cfg, store, moment, force=False):
    """간밤 미국 장 글. force 면 이미 보낸 장이어도 다시 만든다."""
    when, missing = days.last_us_session(moment), []
    if store.get("us_session") == days.compact(when) and not force:
        raise DayOff("새로 끝난 미국 장이 없음")
    spx = quotes.index("S&P500", when, days.compact(when))
    session = spx.days[-1]
    if session != days.compact(when):
        if not force:
            raise NotReady("S&P500 시세 날짜가 %s" % session)
        when = days.parse(session)
    rest = {n: same_day_index(n, when, session, missing) for n in ("나스닥", "다우", "반도체지수", "VIX")}
    ten = attempt(quotes.us10y, name="미국 10년 금리", missing=missing)
    fx = attempt(quotes.usdkrw, name="원/달러", missing=missing)
    ndx, sox, vix = rest["나스닥"], rest["반도체지수"], rest["VIX"]

    view, result = recommend("us", store, spx, when, lambda wide: mood.usa(
        spx.close, ndx.close if ndx else None, sox.close if sox else None, wide,
        vix.close[-1] if vix else None, ten.close if ten else None))

    shown = [("S&P500", spx)] + [(n, rest[n]) for n in ("나스닥", "다우", "반도체지수") if rest[n]]
    pairs = [(n, b.close[-1] / b.close[-2] - 1) for n, b in shown]
    lines = [message.index_line(n, b) for n, b in shown]
    extra = []
    if vix:
        extra.append("VIX %.1f" % vix.close[-1])
    if ten:
        extra.append("미국 10년 금리 %.2f%%" % ten.close[-1])
    if fx:
        extra.append("원/달러 %s원" % format(fx.close[-1], ",.1f"))
    if extra:
        lines.append(", ".join(extra))

    items, failed = news.collect("morning", days.from_new_york(when, 8), moment)
    headline, points, by_ai = summarize(cfg, "morning", lines, items, pairs[0][1])
    blocks = [
        ["<b>미국 증시 마감 %s</b>" % days.short(when), message.esc(headline or message.simple_headline(pairs))],
        [message.esc(x) for x in lines],
        message.mood_block(view, view["before"]),
        message.news_block("간밤 소식" if by_ai else "간밤 주요 기사", points),
        message.picks_block(result, "us"),
        message.events_block(days.events(moment)),
        notes(missing + failed, moment),
    ]
    return Brief("us", session, message.join(blocks), view["label"], result)


# ── 꼬리말 ───────────────────────────────────────────────


def records(store, result):
    """지금까지 끝난 추천 성적. result: 오늘 국내 추천(오늘 뺀 종목도 성적에 넣는다)"""
    rows = []
    for market, title, bench in (("kr", "국내", "코스피"), ("us", "미국", "S&P500")):
        closed = store.get("closed", market, default=[]) + (result["dropped"] if market == "kr" else [])
        summary = advice.record(closed)
        if summary:
            rows.append((title, bench) + summary)
    return rows


def notes(missing, moment):
    out = []
    if missing:
        out.append("<i>받지 못한 자료: %s</i>" % message.esc(", ".join(dict.fromkeys(missing))))
    if days.needs_new_year(moment):
        out.append("<i>내년 휴장일과 일정을 봇에 추가해야 합니다 (marketbot/days.py)</i>")
    return out


def make(slot, cfg, store, moment, force=False):
    return (morning_brief if slot == "morning" else close_brief)(cfg, store, moment, force)

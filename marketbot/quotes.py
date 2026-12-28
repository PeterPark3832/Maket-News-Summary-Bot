"""시세와 수급. 네이버 증권에서 받고, 지수·환율·금리는 야후를 예비로 쓴다."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import lists, net
from .picks import Bars

CHART = "https://api.stock.naver.com/chart/%s/%s/day?startDateTime=%s0000&endDateTime=%s2359"
MOBILE = "https://m.stock.naver.com/api/"
WORLD = "https://api.stock.naver.com/"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d"

# 이름: (네이버 종류, 네이버 코드, 야후 코드)
INDEX = {
    "코스피": ("domestic/index", "KOSPI", "^KS11"),
    "코스닥": ("domestic/index", "KOSDAQ", "^KQ11"),
    "S&P500": ("foreign/index", ".INX", "^GSPC"),
    "나스닥": ("foreign/index", ".IXIC", "^IXIC"),
    "다우": ("foreign/index", ".DJI", "^DJI"),
    "반도체지수": ("foreign/index", ".SOX", "^SOX"),
    "VIX": ("foreign/index", ".VIX", "^VIX"),
}


def number(text):
    """'+1,234' -> 1234.0"""
    return float(str(text).replace(",", "").replace("+", "").strip())


def _span(today, days=250):
    return (today - timedelta(days=days)).strftime("%Y%m%d"), today.strftime("%Y%m%d")


def naver_daily(kind, code, today):
    """일별 시세 (약 8개월). 종가가 비어 있는 날은 뺀다."""
    start, end = _span(today)
    rows = net.get_json(CHART % (kind, quote(code), start, end))
    if not isinstance(rows, list):
        raise net.NetError("api.stock.naver.com: 시세가 비어 있음")
    rows = [r for r in rows if r.get("closePrice")]
    if not rows:
        raise net.NetError("api.stock.naver.com: 시세가 비어 있음")
    rows.sort(key=lambda r: r["localDate"])
    return Bars(
        [r["localDate"] for r in rows],
        [r["closePrice"] for r in rows],
        [r.get("highPrice") or r["closePrice"] for r in rows],
        [r["closePrice"] * (r.get("accumulatedTradingVolume") or 0) for r in rows],
        [r.get("foreignRetentionRate") for r in rows],
    )


def yahoo_daily(symbol):
    data = net.get_json(YAHOO % quote(symbol))
    try:
        r = data["chart"]["result"][0]
        shift = timezone(timedelta(seconds=r["meta"].get("gmtoffset", 0)))
        close = r["indicators"]["quote"][0]["close"]
        pairs = [(datetime.fromtimestamp(t, shift).strftime("%Y%m%d"), c)
                 for t, c in zip(r["timestamp"], close) if c]
    except (KeyError, IndexError, TypeError):
        raise net.NetError("query1.finance.yahoo.com: 시세가 비어 있음")
    if not pairs:
        raise net.NetError("query1.finance.yahoo.com: 시세가 비어 있음")
    return Bars([p[0] for p in pairs], [p[1] for p in pairs])


def index(name, today, need=""):
    """지수 시세. need('20261228')까지 올라와 있지 않으면 야후도 찾아본다."""
    kind, code, backup = INDEX[name]
    bars = None
    try:
        bars = naver_daily(kind, code, today)
        if bars.days[-1] >= need:
            return bars
    except net.NetError:
        pass
    try:
        other = yahoo_daily(backup)
    except net.NetError:
        if bars is None:
            raise
        return bars
    return other if bars is None or other.days[-1] > bars.days[-1] else bars


def _prices(path):
    rows = net.get_json(WORLD + "marketindex/%s/prices?page=1&pageSize=60" % path)
    if not isinstance(rows, list) or not rows:
        raise net.NetError("api.stock.naver.com: 시세가 비어 있음")
    pairs = sorted((r["localTradedAt"][:10].replace("-", ""), number(r["closePrice"])) for r in rows)
    return Bars([p[0] for p in pairs], [p[1] for p in pairs])


def usdkrw():
    try:
        return _prices("exchange/FX_USDKRW")
    except net.NetError:
        return yahoo_daily("KRW=X")


def us10y():
    try:
        return _prices("bond/US10YT=RR")
    except net.NetError:
        return yahoo_daily("^TNX")


def flows(day, market="KOSPI"):
    """그날의 투자자별 순매수(억원). day: '20261228'"""
    r = net.get_json(MOBILE + "index/%s/trend?bizdate=%s" % (market, day))
    if r.get("bizdate") != day:
        raise net.NetError("m.stock.naver.com: %s 수급이 아직 없음" % day)
    return {"외국인": number(r["foreignValue"]), "기관": number(r["institutionalValue"]),
            "개인": number(r["personalValue"])}


def up_down(market="KOSPI"):
    """오른 종목 수, 내린 종목 수"""
    r = net.get_json(MOBILE + "index/%s/integration" % market)["upDownStockInfo"]
    return int(number(r["riseCount"])), int(number(r["fallCount"]))


def kr_stocks(sectors):
    """코스피 시총 상위 100, 코스닥 상위 50 가운데 보통주.

    sectors: 업종 번호를 기억해 두는 사전. 처음 보는 종목만 따로 조회해서 채운다.
    """
    out = []
    for market, size in (("KOSPI", 100), ("KOSDAQ", 50)):
        data = net.get_json(MOBILE + "stocks/marketValue/%s?page=1&pageSize=%d" % (market, size))
        for s in data.get("stocks") or []:
            code = str(s.get("itemCode") or "")
            if s.get("stockEndType") != "stock" or not code.endswith("0") or "스팩" in s["stockName"]:
                continue
            if (s.get("tradeStopType") or {}).get("code", "1") != "1":
                continue  # 거래 정지
            out.append({"code": code, "name": s["stockName"]})

    def lookup(code):
        return net.get_json(MOBILE + "stock/%s/integration" % code).get("industryCode")

    unknown = [s["code"] for s in out if s["code"] not in sectors]
    for code, found in zip(unknown, net.many(lookup, unknown)):
        if found:
            sectors[code] = str(found)
    for s in out:
        s["sector"] = lists.kr_sector(sectors.get(s["code"]))
    return out


def us_stocks():
    """나스닥·뉴욕 시총 상위 60개씩 가운데 미국 주식"""
    out = []
    for market in ("NASDAQ", "NYSE"):
        data = net.get_json(WORLD + "stock/exchange/%s/marketValue?page=1&pageSize=60" % market)
        for s in data.get("stocks") or []:
            code = s.get("reutersCode") or ""
            if s.get("stockEndType") != "stock" or "ADR" in s["stockName"] or code in lists.US_SKIP:
                continue
            symbol = s.get("symbolCode") or code.split(".")[0]
            out.append({"code": code, "name": us_name(s["stockName"], symbol),
                        "sector": lists.us_sector(symbol, s.get("reutersIndustryCode"))})
    return out


def us_name(name, symbol):
    """'P&G(프록터 & 갬블)' -> 'P&G (PG)', '버크셔 해서웨이 Class B' -> '버크셔 해서웨이 (BRK.B)'"""
    name = name.split("(")[0].split(" Class ")[0].strip() or name
    if symbol[-1:].islower():
        symbol = symbol[:-1] + "." + symbol[-1].upper()
    return name if name == symbol else "%s (%s)" % (name, symbol)


def with_bars(kind, items, today):
    """종목마다 일별 시세를 붙인다. 못 받은 종목은 빠진다."""
    bars = net.many(lambda it: naver_daily(kind, it["code"], today), items)
    return [dict(it, bars=b) for it, b in zip(items, bars) if b]


# 최근 공시에 이런 말이 있으면 추천하지 않는다
RISK_WORDS = ("유상증자", "전환사채", "신주인수권부사채", "교환사채", "횡령", "배임", "거래정지", "상장폐지", "관리종목",
              "불성실공시", "감사의견", "회생절차", "파산", "공개매수", "주식교환", "회사합병", "회사분할", "영업정지")


def risk_notice(code, today, days=30):
    """최근 한 달 공시 가운데 주의할 제목. 없으면 None"""
    since = (today - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = net.get_json(MOBILE + "stock/%s/disclosure?page=1&pageSize=30" % code)
    for r in rows if isinstance(rows, list) else []:
        title = r.get("title") or ""
        if (r.get("datetime") or "") < since or "종속회사" in title or "자회사" in title:
            continue
        for word in RISK_WORDS:
            if word in title.replace(" ", ""):
                return word
    return None

"""시세를 받아 추천 목록을 만들고, 지난 추천의 성적을 계산한다."""
from __future__ import annotations

from . import lists, message, picks


def _since(bars, day, fallback=None):
    """추천한 날 종가 대비 수익률. 액면분할이 있어도 맞도록 수정된 일별 시세에서 다시 찾는다."""
    for i in range(len(bars.days) - 1, -1, -1):
        if bars.days[i] <= day:
            return bars.close[-1] / bars.close[i] - 1
    return bars.close[-1] / fallback - 1 if fallback else 0.0


def sector_places(ranked):
    """업종별 순위: {업종: (몇 위, 전체 몇 개)}"""
    strength = {}
    for x in ranked:
        strength[x["sector"]] = x["strength"]
    order = sorted((s for s in strength if s != "기타"), key=lambda s: -strength[s])
    return {s: (i + 1, len(order)) for i, s in enumerate(order)}


def build(market, mode, stocks, etfs, bench, held, risk=None):
    """추천 목록을 만든다.

    stocks: [{code, name, sector, bars}], etfs: [{code, name, kind, bars}], bench: 지수 시세
    held: 지난 추천 [{code, name, type, since, price, sector 또는 kind}]
    risk: 종목코드를 받아 최근 공시의 위험 단어나 None 을 돌려주는 함수
    """
    bars = {x["code"]: x["bars"] for x in stocks + etfs}
    s_items = [dict(code=x["code"], name=x["name"], sector=x["sector"], f=picks.features(x["bars"])) for x in stocks]
    e_items = [dict(code=x["code"], name=x["name"], kind=x["kind"], f=picks.features(x["bars"])) for x in etfs]
    s_items = [x for x in s_items if x["f"]]
    e_items = [x for x in e_items if x["f"]]

    ranked = picks.rank_stocks(s_items, mode, min_value=1e10 if market == "kr" else 0)
    funds = picks.rank_etfs(e_items, mode)
    filler_code = lists.KR_FILLER if market == "kr" else lists.US_FILLER
    filler = next((x for x in e_items if x["code"] == filler_code), None)

    blocked, seen = {}, set()
    for _ in range(12):
        chosen, dropped = picks.choose(mode, ranked, funds, held, filler, blocked)
        if risk is None:
            break
        fresh = [p["code"] for p in chosen if p["type"] == "stock" and p["code"] not in seen]
        seen.update(fresh)
        found = {c: w for c, w in ((c, risk(c)) for c in fresh) if w}
        if not found:
            break
        blocked.update(found)

    today = bench.days[-1]
    bench_r60 = picks.change(bench.close, 60)
    bench_name = "코스피" if market == "kr" else "S&P500"
    places = sector_places(ranked)
    before = {h["code"]: h for h in held}
    out = []
    for p in chosen:
        row = {k: p[k] for k in ("code", "name", "type", "sector", "kind") if k in p}
        row["price"] = p["f"]["price"]
        old = before.get(p["code"])
        if old:
            row.update(since=old["since"], start=old.get("start"), new=False,
                       ret=_since(bars[p["code"]], old["since"], old.get("start")))
        else:
            row.update(since=today, start=row["price"], new=True, ret=0.0,
                       why=message.why(p, bench_name, bench_r60, places))
        out.append(row)
    gone = []
    for code, reason in dropped.items():
        old = before[code]
        b = bars.get(code)
        gone.append({"code": code, "name": old["name"], "type": old["type"], "since": old["since"], "until": today,
                     "reason": reason, "ret": _since(b, old["since"], old.get("start")) if b else None,
                     "bench": _since(bench, old["since"])})
    return {"mode": mode, "picks": out, "dropped": gone}


def keep_as_is(held, bars=None):
    """시세를 충분히 받지 못한 날: 지난 추천을 그대로 보여준다."""
    rows = []
    for h in held:
        b = (bars or {}).get(h["code"])
        rows.append(dict(h, new=False, price=b.close[-1] if b else h.get("last") or h["start"],
                         ret=_since(b, h["since"], h.get("start")) if b else h.get("ret", 0.0)))
    return {"mode": None, "picks": rows, "dropped": [], "frozen": True}


def remember(result):
    """다음 날 이어서 볼 수 있게 저장할 모양으로"""
    keep = ("code", "name", "type", "sector", "kind", "since", "start", "ret")
    return [dict({k: p[k] for k in keep if k in p}, last=p["price"]) for p in result["picks"]]


def record(closed):
    """끝난 추천 성적: (개수, 오른 수, 평균, 같은 기간 지수 평균). 5개가 안 되면 None"""
    rows = [c for c in closed if c.get("ret") is not None and c["type"] == "stock"]
    if len(rows) < 5:
        return None
    n = len(rows)
    return n, sum(1 for c in rows if c["ret"] > 0), sum(c["ret"] for c in rows) / n, sum(c["bench"] for c in rows) / n

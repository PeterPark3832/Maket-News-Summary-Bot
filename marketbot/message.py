"""보낼 글 만들기. 숫자 표기와 문장은 모두 여기서 정한다."""
from __future__ import annotations

import html
import re

from . import days
from .picks import NEUTRAL, STRONG, WEAK

LIMIT = 4000  # 텔레그램 한 통은 4096자까지


def esc(text):
    return html.escape(str(text), quote=False)


def link(text, url):
    if not url:
        return esc(text)
    return '<a href="%s">%s</a>' % (html.escape(url, quote=True), esc(text))


def plain(text):
    """꾸밈 태그를 뺀 글 (화면 출력, 태그 오류 때 재전송용)"""
    text = re.sub(r'<a href="([^"]*)">(.*?)</a>', r"\2", text)
    return html.unescape(re.sub(r"</?b>|</?i>", "", text))


def pct(x, digits=2):
    return "%+.*f%%" % (digits, 100 * x)


def money(eok):
    """억원 단위 숫자를 '+1조 7,013억'으로"""
    sign = "+" if eok > 0 else "-" if eok < 0 else ""
    n = int(round(abs(eok)))
    jo, rest = divmod(n, 10000)
    body = ("%s조" % format(jo, ",") + (" %s억" % format(rest, ",") if rest else "")) if jo else "%s억" % format(rest, ",")
    return sign + body


def price(value, market):
    if market == "us":
        return "$%s" % format(value, ",.2f")
    return "%s원" % format(int(round(value)), ",")


def index_line(name, bars):
    c = bars.close
    return "%s %s (%s)" % (name, format(c[-1], ",.2f"), pct(c[-1] / c[-2] - 1))


def josa(word, closed, opened):
    """앞말의 받침에 맞는 조사를 붙인다: josa('코스닥', '은', '는') -> '코스닥은'"""
    last = word[-1]
    if "가" <= last <= "힣":
        return word + (closed if (ord(last) - 0xAC00) % 28 else opened)
    return word + (closed if last in "013678" else opened)


def simple_headline(pairs):
    """AI 요약이 없을 때 쓰는 한 줄: [(이름, 등락률)]. 앞의 두 개만 쓴다."""
    parts = []
    for name, x in pairs[:2]:
        name = josa(name, "은", "는")
        if abs(x) < 0.0005:
            parts.append((name, "거의 그대로였", 0))
        else:
            parts.append(("%s %.2f%%" % (name, abs(100 * x)), "올랐" if x > 0 else "내렸", 1 if x > 0 else -1))
    if len(parts) == 1:
        return "%s %s습니다." % parts[0][:2]
    (a, verb_a, way_a), (b, verb_b, way_b) = parts
    if way_a == way_b:
        return "%s, %s %s습니다." % (a, b, verb_a) if way_a else "두 지수 모두 거의 그대로였습니다."
    return "%s %s%s %s %s습니다." % (a, verb_a, "지만" if way_a * way_b < 0 else "고", b, verb_b)


def mood_block(mood, before=None):
    """시장 판단과 근거. 강세·약세면 같은 방향의 근거를, 중립이면 좋은 쪽과 나쁜 쪽을 함께 보여준다."""
    name = mood["label"]
    good = [p[1] for p in sorted(mood["parts"], key=lambda p: -p[0]) if p[0] > 0]
    bad = [p[1] for p in sorted(mood["parts"], key=lambda p: p[0]) if p[0] < 0]
    if name == STRONG:
        lines = good[:3]
    elif name == WEAK:
        lines = bad[:3]
    else:
        lines = ["%s: %s" % (side, ", ".join(rows[:2])) for side, rows in (("좋은 쪽", good), ("나쁜 쪽", bad)) if rows]
    head = "<b>시장 판단: %s</b>" % name
    if before and before != name:
        head += " (이전: %s)" % before
    return [head] + ["• " + esc(x) for x in lines]


MIX = {
    STRONG: "흐름이 좋아 강한 업종의 주식 위주로 골랐습니다.",
    NEUTRAL: "방향이 엇갈려 주식과 ETF를 섞었습니다.",
    WEAK: "약세라 주식을 줄이고 덜 흔들리는 ETF를 늘렸습니다.",
}

ETF_WHY = {
    "국내지수": "국내 시장 전체에 나눠 담는 ETF입니다.",
    "미국지수": "미국 시장 전체에 나눠 담는 ETF입니다.",
    "지수": "시장 전체에 나눠 담는 ETF입니다.",
    "배당": "배당주 묶음이라 지수보다 덜 흔들리는 편입니다.",
    "저변동": "하루 변동이 작은 주식만 모아 지수보다 덜 흔들리는 편입니다.",
    "리츠": "부동산 임대 수익을 나누는 ETF입니다.",
    "금": "주식과 따로 움직일 때가 많은 금입니다.",
    "달러": "달러가 오를 때 버팀목이 됩니다.",
    "채권": "주식이 약할 때 버팀목이 되는 채권입니다.",
    "단기채": "조건에 맞는 ETF가 모자라 현금 대신 넣었습니다.",
    "업종": "최근 흐름이 가장 좋은 업종 ETF입니다.",
}


def why(pick, bench_name, bench_r60, sector_place):
    """새로 추천한 이유. 계산한 숫자만 쓴다."""
    f = pick["f"]
    if pick["type"] == "etf":
        head = "" if pick["kind"] == "단기채" else "석 달 %s. " % pct(f["r60"], 1)
        return head + ETF_WHY.get(pick["kind"], "")
    if f["r60"] > bench_r60:
        out = ["석 달 %s로 %s(%s)보다 강함" % (pct(f["r60"], 0), bench_name, pct(bench_r60, 0))]
    else:
        out = ["석 달 %s (%s %s)" % (pct(f["r60"], 0), bench_name, pct(bench_r60, 0))]
    place, total = sector_place.get(pick["sector"], (0, 0))
    if place and place <= max(3, total // 4):
        out.append("업종 흐름 %d개 중 %d위" % (total, place))
    if f.get("foreign20") is not None and f["foreign20"] >= 0.1:
        out.append("외국인 지분 한 달 새 +%.1f%%p" % f["foreign20"])
    if len(out) < 3 and f["vol"] < 0.018:
        out.append("하루 변동이 작은 편")
    return ", ".join(out[:3])


def picks_block(result, market):
    """추천 종목 묶음. result: brief.recommend() 가 돌려준 추천"""
    lines = ["<b>추천 종목</b> (참고용)"]
    if result.get("frozen"):
        lines.append("시세를 충분히 받지 못해 %s" % (
            "지난 추천을 그대로 둡니다." if result["picks"] else "오늘은 추천을 건너뜁니다."))
    else:
        lines.append(MIX[result["mode"]])
    for p in result["picks"]:
        tag = p.get("sector") or p.get("kind") or ""
        head = "• <b>%s</b> %s" % (esc(p["name"]), price(p["price"], market))
        if p.get("new"):
            lines.append(head + " · 새로")
            lines.append("  " + esc(p["why"]))
        else:
            lines.append("%s · %s부터 %s" % (head, days.short(days.parse(p["since"])).split("(")[0], pct(p["ret"], 1)) + (
                " · " + esc(tag) if tag and p["type"] == "stock" else ""))
    for d in result["dropped"]:
        lines.append("뺌: %s · %s%s" % (esc(d["name"]), esc(d["reason"]),
                                       " · %s" % pct(d["ret"], 1) if d.get("ret") is not None else ""))
    return lines


def record_block(rows):
    """지금까지 추천 성적: [(시장 이름, 지수 이름, 개수, 오른 수, 평균, 지수 평균)]"""
    lines = []
    for title, bench, n, up, avg, base in rows:
        lines.append("%s: 끝난 추천 %d개 중 %d개 상승, 평균 %s (같은 기간 %s %s)" % (
            title, n, up, pct(avg, 1), bench, pct(base, 1)))
    return ["<b>추천 성적</b>"] + lines if lines else []


def news_block(title, points):
    """points: [(문장, [기사])]"""
    if not points:
        return []
    lines = ["<b>%s</b>" % title]
    for text, items in points:
        names, marks = set(), []
        for it in items:
            if it.source not in names:
                names.add(it.source)
                marks.append(link(it.source, it.url))
        lines.append("• %s (%s)" % (esc(text), ", ".join(marks)))
    return lines


def events_block(rows, limit=4):
    if not rows:
        return []
    lines = ["<b>일정</b>"]
    for when, text in rows[:limit]:
        clock = "" if "휴장" in text or "만기" in text or "개장" in text else " %d:%02d" % (when.hour, when.minute)
        lines.append("%s%s %s" % (days.short(when.date()), clock, esc(text)))
    return lines


def join(blocks):
    """묶음 사이를 한 줄씩 띄워 합친다. 너무 길면 뒤쪽 덜 중요한 묶음부터 뺀다."""
    blocks = [b for b in blocks if b]
    text = "\n\n".join("\n".join(b) for b in blocks)
    while len(plain(text)) > LIMIT and len(blocks) > 2:
        blocks.pop()
        text = "\n\n".join("\n".join(b) for b in blocks)
    return text

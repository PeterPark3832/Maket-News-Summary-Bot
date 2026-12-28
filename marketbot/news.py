"""뉴스 모으기. 시장 소식 요약에만 쓰고, 추천 종목을 고르는 데는 쓰지 않는다."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import net
from .days import KST

NAVER_KR = "https://m.stock.naver.com/api/news/list?category=%s&pageSize=%d&page=1"
NAVER_US = "https://api.stock.naver.com/news/worldStock/%s?pageSize=20&page=1"
CNBC = "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=%s"

# (이름, 종류, 주소). 종류: kr=네이버 국내 뉴스, us=네이버 해외 뉴스(로이터 한국어), rss
FEEDS = {
    "close": [
        ("네이버 주요뉴스", "kr", NAVER_KR % ("mainnews", 60)),
        ("네이버 실시간", "kr", NAVER_KR % ("flashnews", 60)),
        ("연합뉴스", "rss", "https://www.yna.co.kr/rss/market.xml"),
        ("매일경제", "rss", "https://www.mk.co.kr/rss/50200011/"),
        ("연합인포맥스", "rss", "https://news.einfomax.co.kr/rss/S1N2.xml"),
    ],
    "morning": [
        ("로이터", "us", NAVER_US % ".IXIC"),
        ("로이터", "us", NAVER_US % ".DJI"),
        ("연합뉴스", "rss", "https://www.yna.co.kr/rss/market.xml"),
        ("연합인포맥스", "rss", "https://news.einfomax.co.kr/rss/S1N21.xml"),
        ("CNBC", "rss", CNBC % "100003114"),
        ("CNBC", "rss", CNBC % "20910258"),
    ],
}

# 시황과 무관한 글
SKIP = re.compile(
    r"\[?(부고|인사|포토|표|게시판|신간|동정|알림|영상|카드뉴스|경제스냅|운세|광고|이벤트|책마을)\]|운세|로또|경품|"
    r"급등주|리딩방|무료 ?체험|비트코인|이더리움|가상자산|암호화폐|코인|crypto|bitcoin|"
    r"뉴욕타임스 경제 뉴스|월스트리트저널 경제 뉴스|주요 기사", re.I)

# 이런 말이 많을수록 시황에 가깝다: (비중, 단어들)
WORDS = {
    "close": [
        (3, "코스피 코스닥 증시 장마감 마감시황 개장시황 외국인 기관 순매수 순매도 배당락"),
        (2, "환율 원·달러 원/달러 금리 한은 한국은행 연준 관세 수출 반도체 삼성전자 SK하이닉스 공매도 밸류업 국고채 유가 특징주 금융당국 금통위"),
        (1, "실적 영업이익 2차전지 조선 방산 바이오 자동차 은행주 자사주 상장 목표주가 물가 중국 미국 엔비디아"),
    ],
    "morning": [
        (3, "뉴욕증시 월가 나스닥 S&P 다우 연준 FOMC 파월 증시 stocks wall-street nasdaq dow fed"),
        (2, "국채 금리 물가 고용 소비 관세 유가 달러 엔비디아 반도체 AI 무역 inflation yields treasury tariff jobs nvidia chip oil"),
        (1, "애플 테슬라 아마존 구글 메타 마이크로소프트 실적 전망 은행 중국 이란 중동 apple tesla amazon google meta microsoft earnings bank china"),
    ],
}


class Item:
    def __init__(self, title, summary, source, url, at):
        self.title, self.summary, self.source, self.url, self.at = title, summary, source, url, at
        self.score = 0


def clean(text):
    """태그와 특수문자 표기를 없앤다. 두 번 감싼 글(&amp;quot;)도 풀어낸다."""
    text = re.sub(r"<!\[CDATA\[|\]\]>", "", text or "")
    text = html.unescape(html.unescape(text))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _when(text):
    text = (text or "").strip()
    try:
        if re.match(r"^\d{14}$", text):
            return datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        if re.match(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$", text):
            return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
        when = parsedate_to_datetime(text)
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone(KST)
    except (ValueError, TypeError, IndexError):
        return None


def parse_rss(text, source):
    out = []
    for block in re.findall(r"<item[\s>].*?</item>", text, re.S):
        def tag(name):
            m = re.search(r"<%s(?:\s[^>]*)?>(.*?)</%s>" % (name, name), block, re.S)
            return m.group(1) if m else ""
        at, title = _when(clean(tag("pubDate") or tag("dc:date"))), clean(tag("title"))
        link = clean(tag("link"))
        if title and at:
            out.append(Item(title, clean(tag("description")), source, link if link.startswith("http") else "", at))
    return out


def parse_naver(rows, source=None):
    out = []
    for r in rows if isinstance(rows, list) else []:
        at, title = _when(r.get("dt")), clean(r.get("tit"))
        if not title or not at:
            continue
        url = ""
        if source is None and r.get("oid") and r.get("aid"):
            url = "https://n.news.naver.com/mnews/article/%s/%s" % (r["oid"], r["aid"])
        out.append(Item(title, clean(r.get("subcontent")), source or clean(r.get("ohnm")) or "네이버", url, at))
    return out


def read(feed):
    name, kind, url = feed
    if kind == "rss":
        return parse_rss(net.get_text(url, tries=2), name)
    return parse_naver(net.get_json(url, tries=2), None if kind == "kr" else name)


def _pattern(word):
    """영어 낱말은 다른 낱말의 일부(said 속의 ai)와 헷갈리지 않게 앞뒤를 확인한다"""
    word = word.lower().replace("-", " ")
    if not re.match(r"^[a-z&]", word):
        return re.compile(re.escape(word))
    return re.compile(r"(?<![a-z])%s%s" % (re.escape(word), r"(?![a-z])" if len(word) <= 3 else ""))


_PATTERNS = {slot: [(weight, _pattern(w)) for weight, words in rows for w in words.split()] for slot, rows in WORDS.items()}


def _score(item, slot):
    text = (item.title + " " + item.title + " " + item.summary[:200]).lower()
    return sum(weight * min(2, len(p.findall(text))) for weight, p in _PATTERNS[slot])


def _tokens(title):
    title = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title.lower())
    words = re.findall(r"[0-9a-z가-힣]+", title)
    return {w[:3] for w in words if len(w) > 1}


def similar(a, b):
    """제목이 거의 같은 소식인가"""
    x, y = _tokens(a), _tokens(b)
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= 0.5


def pick(items, slot, start, end, limit=22, per_source=7):
    """기간 안의 글에서 시황과 관련 있는 것만, 겹치지 않게, 한 곳에 쏠리지 않게 고른다."""
    pool = []
    for it in items:
        if not (start <= it.at <= end + timedelta(minutes=5)) or SKIP.search(it.title):
            continue
        it.score = _score(it, slot)
        if it.score >= 4:
            pool.append(it)
    pool.sort(key=lambda it: (-it.score, -it.at.timestamp()))
    out, used = [], {}
    for it in pool:
        if len(out) >= limit:
            break
        if used.get(it.source, 0) >= per_source or any(similar(it.title, o.title) for o in out):
            continue
        used[it.source] = used.get(it.source, 0) + 1
        out.append(it)
    return out


_WRAP = re.compile(r"코스피|코스닥|증시|뉴욕|월가|나스닥|S&P")


def varied(items, limit=4):
    """AI 요약이 없을 때 제목만 보여줄 기사. 지수 기사는 하나만 넣고 나머지는 다른 소식으로 고른다."""
    out, wrap = [], False
    for it in items:
        if _WRAP.search(it.title):
            if wrap:
                continue
            wrap = True
        out.append(it)
    return (out if len(out) >= 3 else items)[:limit]


def collect(slot, start, end):
    """(고른 기사, 접속하지 못한 곳 이름)"""
    feeds = FEEDS[slot]
    results = net.many(read, feeds, workers=5)
    failed = sorted({f[0] for f, r in zip(feeds, results) if r is None})
    items = [it for r in results if r for it in r]
    return pick(items, slot, start, end), failed

#!/usr/bin/env python3
"""
📊 주식 시황 텔레그램 봇 v2
- 한국어 + 영문 RSS 피드로 뉴스 수집 (API 호출 0회)
- 한국 증시 / 미국 증시 분석 분리
- Gemini로 요약 + 투자 조언 생성 (영문 기사 → 한국어 분석)
- 텔레그램으로 시장별 브리핑 전송

크론탭 예시 (평일 오전 8시, 오후 3시 30분):
  0 8 * * 1-5    python3 /home/user/market_bot.py --market kr >> /home/user/market_bot.log 2>&1
  30 15 * * 1-5  python3 /home/user/market_bot.py --market us >> /home/user/market_bot.log 2>&1
"""

import os
import sys
import json
import time
import logging
import argparse
import feedparser
import requests
import holidays
from datetime import datetime
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

# ── 설정 ──────────────────────────────────────────────
GEMINI_API_KEY      = os.getenv("GEMINI_API_KEY", "")
TELEGRAM_TOKEN      = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID    = os.getenv("TELEGRAM_CHAT_ID", "")
# 토픽 방 ID (포럼 그룹의 경우) — 없으면 General로 전송
KR_TOPIC_ID         = os.getenv("KR_TOPIC_ID")   # 한국주식 토픽
US_TOPIC_ID         = os.getenv("US_TOPIC_ID")   # 미국주식 토픽
MARKET_TOPIC_ID     = os.getenv("MARKET_TOPIC_ID", "2")  # Market 시황 토픽

NEWS_PER_FEED = 5
MAX_NEWS      = 15

# ── 로깅 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ── RSS 피드 정의 ──────────────────────────────────────
# market: "kr" | "us"
# lang:   "ko" | "en"
RSS_FEEDS = [
    # ── 국내 (한국 증시) ──
    {
        "name": "한국경제",
        "url": "https://www.hankyung.com/feed/finance",
        "market": "kr", "lang": "ko",
    },
    {
        "name": "매일경제",
        "url": "https://www.mk.co.kr/rss/30100041/",
        "market": "kr", "lang": "ko",
    },
    {
        "name": "연합뉴스 경제",
        "url": "https://www.yna.co.kr/rss/economy.xml",
        "market": "kr", "lang": "ko",
    },
    {
        "name": "머니투데이",
        "url": "https://rss.mt.co.kr/mt/home/financial/mt_finance.xml",
        "market": "kr", "lang": "ko",
    },
    # 한국 관련 영문 기사 (외국인 시각)
    {
        "name": "Korea Herald Business",
        "url": "https://www.koreaherald.com/rss/020100000000.xml",
        "market": "kr", "lang": "en",
    },
    {
        "name": "Yonhap News Economy (EN)",
        "url": "https://en.yna.co.kr/RSS/economy.xml",
        "market": "kr", "lang": "en",
    },

    # ── 해외 (미국 증시) ──
    {
        "name": "Reuters Business",
        "url": "https://feeds.reuters.com/reuters/businessNews",
        "market": "us", "lang": "en",
    },
    {
        "name": "CNBC Markets",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
        "market": "us", "lang": "en",
    },
    {
        "name": "MarketWatch",
        "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        "market": "us", "lang": "en",
    },
    {
        "name": "Seeking Alpha Markets",
        "url": "https://seekingalpha.com/feed.xml",
        "market": "us", "lang": "en",
    },
    {
        "name": "Yahoo Finance",
        "url": "https://finance.yahoo.com/rss/topstories",
        "market": "us", "lang": "en",
    },
    {
        "name": "Investing.com",
        "url": "https://kr.investing.com/rss/news_301.rss",
        "market": "us", "lang": "en",
    },
]


# ── 공휴일 체크 ────────────────────────────────────────
def is_market_open(market: str) -> bool:
    today = datetime.now().date()
    if market == "kr":
        kr_holidays = holidays.KR(years=today.year)
        if today in kr_holidays:
            log.info(f"오늘은 한국 공휴일({kr_holidays[today]})입니다. 건너뜁니다.")
            return False
    elif market == "us":
        us_holidays = holidays.US(years=today.year, state="NY")
        if today in us_holidays:
            log.info(f"오늘은 미국 공휴일({us_holidays[today]})입니다. 건너뜁니다.")
            return False
    return True


# ── 뉴스 수집 ──────────────────────────────────────────
def fetch_rss(feed: dict) -> list[dict]:
    try:
        parsed = feedparser.parse(feed["url"])
        articles = []
        for entry in parsed.entries[:NEWS_PER_FEED]:
            title = BeautifulSoup(entry.get("title", ""), "html.parser").get_text().strip()
            if not title:
                continue
            articles.append({
                "title": title,
                "source": feed["name"],
                "lang": feed["lang"],
                "link": entry.get("link", ""),
            })
        log.info(f"  [{feed['lang'].upper()}] {feed['name']}: {len(articles)}개")
        return articles
    except Exception as e:
        log.warning(f"  {feed['name']} 수집 실패: {e}")
        return []


def collect_news(market: str) -> list[dict]:
    log.info(f"📰 뉴스 수집 시작 (시장: {market.upper()})...")
    feeds = [f for f in RSS_FEEDS if f["market"] == market]
    all_articles = []
    for feed in feeds:
        all_articles.extend(fetch_rss(feed))
        time.sleep(0.5)

    # 중복 제거
    seen, unique = set(), []
    for a in all_articles:
        key = a["title"][:20]
        if key not in seen:
            seen.add(key)
            unique.append(a)

    result = unique[:MAX_NEWS]
    ko_count = sum(1 for a in result if a["lang"] == "ko")
    en_count = sum(1 for a in result if a["lang"] == "en")
    log.info(f"✅ 수집 완료: 총 {len(result)}개 (한국어 {ko_count}개 / 영문 {en_count}개)")
    return result


# ── Gemini 분석 ────────────────────────────────────────
def build_prompt(articles: list[dict], market: str) -> str:
    now = datetime.now()
    if market == "kr":
        session = "장 시작 전" if now.hour < 9 else "오전 장" if now.hour < 12 else "오후 장" if now.hour < 15 else "장 마감 후"
        market_label = "한국 증시 (KOSPI / KOSDAQ)"
        market_context = "외국인·기관 수급, 환율(원/달러), 미국 전일 마감이 한국 증시에 미치는 영향도 함께 분석하세요."
    else:
        session = "장 시작 전" if now.hour < 9 else "오전 장" if now.hour < 16 else "장 마감 후"
        market_label = "미국 증시 (S&P500 / NASDAQ / DOW)"
        market_context = "연준(Fed) 정책, 달러 인덱스, 국채금리, 빅테크 주가 흐름 중심으로 분석하세요."

    # 언어별로 분리해서 프롬프트에 구분 표시
    ko_news = [a for a in articles if a["lang"] == "ko"]
    en_news = [a for a in articles if a["lang"] == "en"]

    news_block = ""
    if ko_news:
        news_block += "【한국어 기사】\n"
        for i, a in enumerate(ko_news, 1):
            news_block += f"{i}. {a['title']} ({a['source']})\n"
    if en_news:
        news_block += "\n【영문 기사】\n"
        for i, a in enumerate(en_news, 1):
            news_block += f"{i}. {a['title']} ({a['source']})\n"

    return f"""오늘 {now.strftime('%Y년 %m월 %d일')} {session} 기준 {market_label} 관련 뉴스입니다.
영문 기사는 한국어로 해석하여 분석에 반영하세요.
{market_context}

{news_block}

위 기사를 바탕으로 한국 개인투자자를 위한 시황 브리핑을 아래 JSON 형식으로 작성하세요.
모든 텍스트는 반드시 한국어로 작성하세요.
마크다운 백틱이나 부연설명 없이 JSON만 출력하세요.

{{
  "market_label": "{market_label}",
  "market_mood": "강세 또는 약세 또는 혼조",
  "one_line": "오늘 시장을 한 문장으로 (한국어)",
  "global_context": "글로벌 매크로 영향 한 줄 (영문 기사 기반, 한국어로 작성)",
  "key_issues": [
    {{"emoji": "📌", "title": "이슈 제목 (한국어)", "summary": "2-3줄 요약 (한국어)"}}
  ],
  "sector_watch": [
    {{"sector": "섹터명", "direction": "상승 또는 하락 또는 보합", "reason": "이유 한 줄 (한국어)"}}
  ],
  "investment_advice": {{
    "stance": "적극매수 또는 매수 또는 관망 또는 매도 또는 적극매도",
    "short_term": "단기(1-2주) 투자 전략 2-3줄 (한국어)",
    "risk_factors": ["리스크1", "리스크2", "리스크3"],
    "watchlist": ["주목 종목/ETF 1", "주목 종목/ETF 2", "주목 종목/ETF 3"]
  }},
  "disclaimer": "투자는 본인 책임입니다. 이 분석은 참고용이며 투자 권유가 아닙니다."
}}

key_issues 3개, sector_watch 3개, risk_factors·watchlist 각 3개."""


def analyze_with_gemini(articles: list[dict], market: str) -> dict:
    log.info("🤖 Gemini 분석 시작...")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    body = {
        "contents": [{"role": "user", "parts": [{"text": build_prompt(articles, market)}]}],
        "systemInstruction": {"parts": [{"text": "너는 20년 경력의 한국·미국 증시 전문 애널리스트야. 영문 기사도 능숙하게 해석하여 한국 개인투자자 관점에서 냉철하고 실용적인 분석을 해줘. 모든 응답은 반드시 한국어로 작성해."}]},
        "generationConfig": {"responseMimeType": "application/json"},
    }
    res = requests.post(url, json=body, timeout=60)
    res.raise_for_status()
    raw = res.json()["candidates"][0]["content"]["parts"][0]["text"]
    try:
        result = json.loads(raw)
        log.info("✅ Gemini 분석 완료")
        return result
    except json.JSONDecodeError:
        log.error("JSON 파싱 실패")
        return {}


# ── 텔레그램 포맷 ──────────────────────────────────────
def format_messages(articles: list[dict], analysis: dict, market: str) -> list[str]:
    now = datetime.now()
    mood = analysis.get("market_mood", "혼조")
    mood_emoji = "🟢" if mood == "강세" else "🔴" if mood == "약세" else "🟡"
    stance = analysis.get("investment_advice", {}).get("stance", "관망")
    stance_emoji = {"적극매수": "🚀", "매수": "📈", "관망": "⏸", "매도": "📉", "적극매도": "🆘"}.get(stance, "⏸")
    header_emoji = "🇰🇷" if market == "kr" else "🇺🇸"
    market_label = analysis.get("market_label", "시장")
    ko_count = sum(1 for a in articles if a["lang"] == "ko")
    en_count = sum(1 for a in articles if a["lang"] == "en")

    # ── 메시지 1: 헤더 + 글로벌 컨텍스트 + 핵심 이슈 ──
    msg1 = (
        f"{header_emoji} *{market_label} 브리핑*\n"
        f"_{now.strftime('%Y년 %m월 %d일 %H:%M')} 기준_\n"
        f"{'─' * 28}\n\n"
        f"{mood_emoji} *시장 분위기: {mood}*\n"
        f"_{analysis.get('one_line', '')}_\n\n"
    )
    global_ctx = analysis.get("global_context", "")
    if global_ctx:
        msg1 += f"🌐 *글로벌 영향*\n{global_ctx}\n\n"

    msg1 += f"{'─' * 28}\n*📌 핵심 이슈*\n"
    for issue in analysis.get("key_issues", []):
        msg1 += f"\n{issue.get('emoji','•')} *{issue.get('title','')}*\n{issue.get('summary','')}\n"

    # ── 메시지 2: 섹터 + 투자 의견 ──
    advice = analysis.get("investment_advice", {})
    msg2 = f"{'─' * 28}\n*📈 섹터 동향*\n"
    for s in analysis.get("sector_watch", []):
        d = s.get("direction", "")
        dir_emoji = "▲" if d == "상승" else "▼" if d == "하락" else "━"
        msg2 += f"{dir_emoji} *{s.get('sector','')}* — {s.get('reason','')}\n"

    msg2 += (
        f"\n{'─' * 28}\n"
        f"*{stance_emoji} 투자 의견: {stance}*\n\n"
        f"{advice.get('short_term', '')}\n\n"
        f"⚠️ *리스크 요인*\n"
    )
    for r in advice.get("risk_factors", []):
        msg2 += f"• {r}\n"
    msg2 += "\n👀 *주목 종목/ETF*\n"
    for w in advice.get("watchlist", []):
        msg2 += f"• {w}\n"

    # ── 메시지 3: 수집 뉴스 목록 ──
    msg3 = (
        f"{'─' * 28}\n"
        f"*📰 수집 뉴스 ({len(articles)}건 | 🇰🇷{ko_count} 🇺🇸{en_count})*\n\n"
    )
    # 한국어 기사
    ko_articles = [a for a in articles if a["lang"] == "ko"]
    if ko_articles:
        msg3 += "🇰🇷 *한국어 기사*\n"
        for i, a in enumerate(ko_articles[:6], 1):
            msg3 += f"{i}. {a['title']} — _{a['source']}_\n"
    # 영문 기사
    en_articles = [a for a in articles if a["lang"] == "en"]
    if en_articles:
        msg3 += "\n🇺🇸 *영문 기사*\n"
        for i, a in enumerate(en_articles[:6], 1):
            msg3 += f"{i}. {a['title']} — _{a['source']}_\n"

    msg3 += f"\n{'─' * 28}\n_{analysis.get('disclaimer', '')}_"

    return [msg1, msg2, msg3]


# ── 텔레그램 전송 ──────────────────────────────────────
def send_telegram(text: str, topic_id: str = None) -> bool:
    """텔레그램 메시지 전송. topic_id 지정 시 해당 포럼 토픽으로 전송."""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    # 토픽 ID가 있으면 해당 방으로 라우팅
    if topic_id:
        payload["message_thread_id"] = int(str(topic_id).split("#")[0].strip())
    try:
        res = requests.post(url, json=payload, timeout=15)
        data = res.json()
        if not data.get("ok"):
            log.error(f"텔레그램 오류: {data.get('description')}")
            return False
        return True
    except Exception as e:
        log.error(f"텔레그램 전송 실패: {e}")
        return False


def send_all(messages: list[str], topic_id: str = None):
    for i, msg in enumerate(messages):
        ok = send_telegram(msg, topic_id=topic_id)
        log.info(f"메시지 {i+1}/{len(messages)} {'✅' if ok else '❌'}")
        if i < len(messages) - 1:
            time.sleep(1)


# ── 메인 ──────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--market",
        choices=["kr", "us", "all"],
        default="all",
        help="분석할 시장: kr(한국) / us(미국) / all(둘 다)",
    )
    args = parser.parse_args()
    markets = ["kr", "us"] if args.market == "all" else [args.market]

    log.info("=" * 50)
    log.info(f"🚀 시황 브리핑 시작: {datetime.now().strftime('%Y-%m-%d %H:%M')} | 시장: {args.market.upper()}")
    log.info("=" * 50)

    if not GEMINI_API_KEY or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log.error("❌ .env 파일에 API 키를 설정하세요.")
        return

    for market in markets:
        if not is_market_open(market):
            continue

        log.info(f"\n{'─'*40}")
        log.info(f"▶ {'한국' if market == 'kr' else '미국'} 증시 분석 시작")
        log.info(f"{'─'*40}")

        try:
            articles = collect_news(market)
            if not articles:
                send_telegram(f"⚠️ {'한국' if market == 'kr' else '미국'} 뉴스 수집 실패", topic_id=MARKET_TOPIC_ID)
                continue

            analysis = analyze_with_gemini(articles, market)
            if not analysis:
                send_telegram(f"⚠️ {'한국' if market == 'kr' else '미국'} AI 분석 실패", topic_id=MARKET_TOPIC_ID)
                continue

            messages = format_messages(articles, analysis, market)
            # 시장별 토픽 라우팅
            # kr → KR_TOPIC_ID (한국주식 토픽)
            # us → US_TOPIC_ID (미국주식 토픽)
            # 둘 다 → MARKET_TOPIC_ID (Market 시황 토픽) 로 오버라이드 가능
            if args.market == "all":
                topic = MARKET_TOPIC_ID
            elif market == "kr":
                topic = KR_TOPIC_ID or MARKET_TOPIC_ID
            else:
                topic = US_TOPIC_ID or MARKET_TOPIC_ID
            send_all(messages, topic_id=topic)

        except Exception as e:
            log.exception(f"❌ 오류: {e}")
            send_telegram(f"⚠️ 오류 발생: {str(e)[:200]}", topic_id=MARKET_TOPIC_ID)

        # 두 시장 연속 실행 시 간격
        if len(markets) > 1 and market == "kr":
            log.info("⏳ 다음 시장 분석까지 5초 대기...")
            time.sleep(5)

    log.info("✅ 전체 완료")


if __name__ == "__main__":
    main()

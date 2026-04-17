#!/usr/bin/env python3
"""
📊 주식 시황 텔레그램 봇
- RSS 피드로 뉴스 수집 (API 호출 0회)
- Gemini로 요약 + 투자 조언 생성
- 텔레그램으로 포맷된 브리핑 전송

크론탭 예시 (평일 오전 8시, 오후 3시):
  0 8,15 * * 1-5 /usr/bin/python3 /home/user/market_bot.py >> /home/user/market_bot.log 2>&1
"""

import os
import json
import time
import logging
import feedparser
import requests
from datetime import datetime
from difflib import SequenceMatcher
from bs4 import BeautifulSoup
from dotenv import load_dotenv

# ✅ 수정 2: python-dotenv로 .env 안전하게 로딩 (특수문자·띄어쓰기 포함 가능)
load_dotenv()

# ── 설정 ──────────────────────────────────────────────
GEMINI_API_KEY   = os.getenv("GEMINI_API_KEY", "")
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# 수집할 뉴스 개수
NEWS_PER_FEED = 5
MAX_TOTAL_NEWS = 15

# ── 로깅 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
log = logging.getLogger(__name__)

# ── RSS 피드 목록 ──────────────────────────────────────
RSS_FEEDS = [
    {
        "name": "한국경제",
        "url": "https://www.hankyung.com/feed/finance",
        "category": "국내증시"
    },
    {
        "name": "매일경제",
        "url": "https://www.mk.co.kr/rss/30100041/",
        "category": "국내증시"
    },
    {
        "name": "연합뉴스 경제",
        "url": "https://www.yna.co.kr/rss/economy.xml",
        "category": "국내경제"
    },
    {
        "name": "네이버 금융뉴스",
        "url": "https://finance.naver.com/news/news_list.naver?mode=LSS2D&section_id=101&section_id2=258",
        "category": "국내증시",
        "is_html": True   # RSS 없이 HTML 파싱
    },
    {
        "name": "Investing.com KR",
        "url": "https://kr.investing.com/rss/news_301.rss",
        "category": "글로벌"
    },
    {
        "name": "Reuters 경제",
        "url": "https://feeds.reuters.com/reuters/businessNews",
        "category": "글로벌"
    },
]


# ── 뉴스 수집 ──────────────────────────────────────────
def fetch_rss(feed: dict) -> list[dict]:
    """RSS 피드에서 뉴스 파싱"""
    try:
        parsed = feedparser.parse(feed["url"])
        articles = []
        for entry in parsed.entries[:NEWS_PER_FEED]:
            title = entry.get("title", "").strip()
            # HTML 태그 제거
            title = BeautifulSoup(title, "html.parser").get_text()
            if not title:
                continue
            articles.append({
                "title": title,
                "source": feed["name"],
                "category": feed["category"],
                "link": entry.get("link", ""),
                "published": entry.get("published", ""),
            })
        log.info(f"  {feed['name']}: {len(articles)}개 수집")
        return articles
    except Exception as e:
        log.warning(f"  {feed['name']} 수집 실패: {e}")
        return []


def fetch_naver_finance() -> list[dict]:
    """네이버 금융 뉴스 HTML 파싱"""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}
        res = requests.get(
            "https://finance.naver.com/news/news_list.naver?mode=LSS2D&section_id=101&section_id2=258",
            headers=headers, timeout=10
        )
        soup = BeautifulSoup(res.text, "html.parser")
        # 네이버 DOM 변경에 대비한 복수 셀렉터 fallback
        selectors = [
            "dl.articleSubject dt a",
            "ul.newsList li a.articleSubject",
            "div.articleSubject a",
            "ul.newsList li dl dt a",
        ]
        items = []
        for sel in selectors:
            items = soup.select(sel)
            if items:
                log.info(f"  네이버금융 셀렉터 사용: {sel!r}")
                break
        articles = []
        for a in items[:NEWS_PER_FEED]:
            title = a.get_text(strip=True)
            if title:
                articles.append({
                    "title": title,
                    "source": "네이버금융",
                    "category": "국내증시",
                    "link": "https://finance.naver.com" + a.get("href", ""),
                    "published": "",
                })
        log.info(f"  네이버금융: {len(articles)}개 수집")
        return articles
    except Exception as e:
        log.warning(f"  네이버금융 수집 실패: {e}")
        return []


def collect_all_news() -> list[dict]:
    """전체 피드에서 뉴스 수집"""
    log.info("📰 뉴스 수집 시작...")
    all_news = []

    for feed in RSS_FEEDS:
        if feed.get("is_html"):
            articles = fetch_naver_finance()
        else:
            articles = fetch_rss(feed)
        all_news.extend(articles)
        time.sleep(0.5)  # 서버 부하 방지

    # 중복 제거 (유사도 기반, 임계값 0.7)
    unique = []
    for a in all_news:
        title = a["title"]
        is_dup = any(
            SequenceMatcher(None, title, u["title"]).ratio() >= 0.7
            for u in unique
        )
        if not is_dup:
            unique.append(a)

    result = unique[:MAX_TOTAL_NEWS]
    log.info(f"✅ 총 {len(result)}개 뉴스 수집 완료")
    return result


# ── Gemini AI 분석 ─────────────────────────────────────
def analyze_with_gemini(articles: list[dict]) -> dict:
    """Gemini로 뉴스 요약 + 투자 조언 생성"""
    log.info("🤖 Gemini 분석 시작...")

    news_text = "\n".join([
        f"{i+1}. [{a['category']}] {a['title']} ({a['source']})"
        for i, a in enumerate(articles)
    ])

    now = datetime.now()
    session = "오전 장 시작" if now.hour < 12 else "오후 장" if now.hour < 16 else "장 마감 후"

    prompt = f"""오늘 {now.strftime('%Y년 %m월 %d일')} {session} 기준 주요 주식 뉴스입니다.

{news_text}

위 뉴스를 바탕으로 개인 투자자를 위한 시황 브리핑을 아래 JSON 형식으로 작성하세요.
마크다운 백틱이나 부연설명 없이 JSON만 출력하세요.

{{
  "market_mood": "강세 또는 약세 또는 혼조",
  "one_line": "오늘 시장을 한 문장으로",
  "key_issues": [
    {{"emoji": "📌", "title": "이슈 제목", "summary": "2-3줄 요약"}}
  ],
  "sector_watch": [
    {{"sector": "섹터명", "direction": "상승 또는 하락 또는 보합", "reason": "이유 한 줄"}}
  ],
  "investment_advice": {{
    "stance": "적극매수 또는 매수 또는 관망 또는 매도 또는 적극매도",
    "short_term": "단기(1-2주) 투자 전략 2-3줄",
    "risk_factors": ["리스크1", "리스크2", "리스크3"],
    "watchlist": ["주목 종목/ETF 1", "주목 종목/ETF 2", "주목 종목/ETF 3"]
  }},
  "disclaimer": "투자는 본인 책임입니다. 이 분석은 참고용이며 투자 권유가 아닙니다."
}}

key_issues는 3개, sector_watch는 3개, risk_factors와 watchlist는 각 3개로 작성하세요."""

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "systemInstruction": {"parts": [{"text": "너는 20년 경력의 한국 주식시장 전문 애널리스트야. 냉철하고 객관적으로 분석하되, 개인 투자자가 이해하기 쉽게 설명해줘."}]},
        "generationConfig": {"responseMimeType": "application/json"},
    }

    max_retries = 3
    for attempt in range(1, max_retries + 1):
        try:
            res = requests.post(url, json=body, timeout=60)
            res.raise_for_status()
            data = res.json()
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
            result = json.loads(raw)
            log.info("✅ Gemini 분석 완료")
            return result
        except (requests.RequestException, KeyError, json.JSONDecodeError) as e:
            log.warning(f"  Gemini 시도 {attempt}/{max_retries} 실패: {e}")
            if attempt < max_retries:
                time.sleep(2 ** attempt)  # 2s, 4s
    log.error("❌ Gemini 분석 최종 실패")
    return {}


# ── 텔레그램 메시지 포맷 ───────────────────────────────
def format_telegram_message(articles: list[dict], analysis: dict) -> list[str]:
    """텔레그램 메시지 생성 (4096자 제한으로 분할)"""
    now = datetime.now()
    mood = analysis.get("market_mood", "혼조")
    mood_emoji = "🟢" if mood == "강세" else "🔴" if mood == "약세" else "🟡"

    stance = analysis.get("investment_advice", {}).get("stance", "관망")
    stance_emoji = {
        "적극매수": "🚀", "매수": "📈", "관망": "⏸",
        "매도": "📉", "적극매도": "🆘"
    }.get(stance, "⏸")

    # ── 메시지 1: 헤더 + 핵심 이슈 ──
    msg1 = f"""📊 *주식 시황 브리핑*
_{now.strftime('%Y년 %m월 %d일 %H:%M')} 기준_
{'─' * 30}

{mood_emoji} *시장 분위기: {mood}*
_{analysis.get('one_line', '')}_

{'─' * 30}
*📌 핵심 이슈*
"""
    for issue in analysis.get("key_issues", []):
        msg1 += f"\n{issue.get('emoji','•')} *{issue.get('title','')}*\n{issue.get('summary','')}\n"

    # ── 메시지 2: 섹터 + 투자 조언 ──
    advice = analysis.get("investment_advice", {})
    msg2 = f"""{'─' * 30}
*📈 섹터 동향*
"""
    for s in analysis.get("sector_watch", []):
        dir_emoji = "▲" if s.get("direction") == "상승" else "▼" if s.get("direction") == "하락" else "━"
        msg2 += f"{dir_emoji} *{s.get('sector','')}* — {s.get('reason','')}\n"

    msg2 += f"""
{'─' * 30}
*{stance_emoji} 투자 의견: {stance}*

{advice.get('short_term', '')}

⚠️ *리스크 요인*
"""
    for r in advice.get("risk_factors", []):
        msg2 += f"• {r}\n"

    msg2 += f"""
👀 *주목 종목/ETF*
"""
    for w in advice.get("watchlist", []):
        msg2 += f"• {w}\n"

    # ── 메시지 3: 뉴스 원문 목록 ──
    msg3 = f"{'─' * 30}\n*📰 수집된 뉴스 ({len(articles)}건)*\n\n"
    for i, a in enumerate(articles[:10]):
        msg3 += f"{i+1}. {a['title']} — _{a['source']}_\n"

    msg3 += f"\n{'─' * 30}\n_{analysis.get('disclaimer', '')}_"

    return [msg1, msg2, msg3]


# ── 텔레그램 전송 ──────────────────────────────────────
def send_telegram(text: str, parse_mode: str = "Markdown") -> bool:
    """텔레그램 메시지 전송"""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        res = requests.post(url, json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }, timeout=15)
        data = res.json()
        if not data.get("ok"):
            log.error(f"텔레그램 전송 실패: {data.get('description')}")
            return False
        return True
    except Exception as e:
        log.error(f"텔레그램 전송 오류: {e}")
        return False


def send_all_messages(messages: list[str]) -> None:
    """분할된 메시지 순서대로 전송"""
    for i, msg in enumerate(messages):
        ok = send_telegram(msg)
        log.info(f"메시지 {i+1}/{len(messages)} 전송 {'✅' if ok else '❌'}")
        if i < len(messages) - 1:
            time.sleep(1)  # 텔레그램 rate limit 방지


# ── 메인 ──────────────────────────────────────────────
def main():
    start = time.time()
    log.info("=" * 50)
    log.info(f"🚀 시황 브리핑 시작: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log.info("=" * 50)

    # 환경변수 체크
    if not GEMINI_API_KEY or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log.error("❌ API 키 또는 텔레그램 토큰이 설정되지 않았습니다.")
        log.error("   .env 파일을 확인하거나 환경변수를 설정하세요.")
        return

    try:
        # 1. 뉴스 수집
        articles = collect_all_news()
        if not articles:
            log.error("❌ 수집된 뉴스가 없습니다.")
            send_telegram("⚠️ 오늘 뉴스 수집에 실패했습니다. 로그를 확인하세요.")
            return

        # 2. AI 분석
        analysis = analyze_with_gemini(articles)
        if not analysis:
            log.error("❌ AI 분석 실패")
            send_telegram("⚠️ AI 분석에 실패했습니다. 로그를 확인하세요.")
            return

        # 3. 텔레그램 전송
        log.info("✈️  텔레그램 전송 시작...")
        messages = format_telegram_message(articles, analysis)
        send_all_messages(messages)

        elapsed = time.time() - start
        log.info(f"✅ 완료! 소요시간: {elapsed:.1f}초")

    except Exception as e:
        log.exception(f"❌ 예상치 못한 오류: {e}")
        send_telegram(f"⚠️ 브리핑 생성 중 오류 발생:\n{str(e)[:200]}")


if __name__ == "__main__":
    main()

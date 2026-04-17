#!/usr/bin/env python3
"""
📊 주식 시황 텔레그램 봇 v4
- RSS 피드로 뉴스 수집 (API 호출 0회)
- Yahoo Finance로 주요 지수·환율 실시간 수집
- 이전 브리핑 대비 변화 감지
- Gemini로 요약 + 투자 조언 생성
- 텔레그램으로 포맷된 브리핑 전송
- [v4] 실행 이력 기록 및 성공률 통계
- [v4] 피드별 헬스 체크 (연속 실패 경고·자동 스킵)
- [v4] 운영 현황 요약 블록

크론탭 예시 (평일 오전 8시, 오후 3시):
  0 8,15 * * 1-5 /usr/bin/python3 /home/user/market_bot_v4.py >> /home/user/market_bot.log 2>&1
"""

import os
import json
import time
import logging
import feedparser
import requests
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

# ── 설정 ──────────────────────────────────────────────
GEMINI_API_KEY   = os.getenv("GEMINI_API_KEY", "")
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

NEWS_PER_FEED  = 5
MAX_TOTAL_NEWS = 15

BASE_DIR           = Path(__file__).parent
LAST_BRIEFING_PATH = BASE_DIR / ".last_briefing.json"
RUN_HISTORY_PATH   = BASE_DIR / ".run_history.json"
FEED_HEALTH_PATH   = BASE_DIR / ".feed_health.json"

MAX_HISTORY        = 30   # 보관할 최대 실행 이력 수
FAIL_WARN_THRESHOLD = 3   # 연속 실패 → 텔레그램 경고
FAIL_SKIP_THRESHOLD = 5   # 연속 실패 → 해당 피드 자동 스킵

# ── 로깅 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
log = logging.getLogger(__name__)

# ── RSS 피드 목록 ──────────────────────────────────────
RSS_FEEDS = [
    {"name": "한국경제",       "url": "https://www.hankyung.com/feed/finance",                                                         "category": "국내증시"},
    {"name": "매일경제",       "url": "https://www.mk.co.kr/rss/30100041/",                                                            "category": "국내증시"},
    {"name": "연합뉴스 경제",  "url": "https://www.yna.co.kr/rss/economy.xml",                                                        "category": "국내경제"},
    {"name": "네이버 금융뉴스","url": "https://finance.naver.com/news/news_list.naver?mode=LSS2D&section_id=101&section_id2=258",      "category": "국내증시", "is_html": True},
    {"name": "Investing.com KR","url": "https://kr.investing.com/rss/news_301.rss",                                                   "category": "글로벌"},
    {"name": "Reuters 경제",   "url": "https://feeds.reuters.com/reuters/businessNews",                                                "category": "글로벌"},
]

# ── 수집할 지수·환율 심볼 ─────────────────────────────
MARKET_SYMBOLS = {
    "^KS11":    "코스피",
    "^KQ11":    "코스닥",
    "^GSPC":    "S&P 500",
    "^IXIC":    "나스닥",
    "USDKRW=X": "달러/원",
}


# ══════════════════════════════════════════════════════
# [v4] 실행 이력
# ══════════════════════════════════════════════════════

def load_run_history() -> list[dict]:
    try:
        if RUN_HISTORY_PATH.exists():
            return json.loads(RUN_HISTORY_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return []


def append_run_history(record: dict) -> None:
    """실행 결과 1건을 이력에 추가하고 최근 MAX_HISTORY개만 유지"""
    history = load_run_history()
    history.append(record)
    history = history[-MAX_HISTORY:]
    try:
        RUN_HISTORY_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        log.warning(f"  실행 이력 저장 실패: {e}")


def build_ops_summary(feed_health: dict) -> str:
    """운영 현황 요약 텍스트 생성"""
    history = load_run_history()
    if not history:
        return ""

    recent = history[-10:]
    success_count = sum(1 for r in recent if r.get("success"))
    success_rate  = success_count / len(recent) * 100
    avg_elapsed   = sum(r.get("elapsed", 0) for r in recent if r.get("success")) / max(success_count, 1)

    lines = [
        f"⚙️ *운영 현황* (최근 {len(recent)}회)",
        f"성공률: {success_rate:.0f}%  평균: {avg_elapsed:.1f}초",
    ]

    # 불안정 피드 목록
    unstable = [
        f"{name}({info['consecutive_fails']}회)"
        for name, info in feed_health.items()
        if info.get("consecutive_fails", 0) >= FAIL_WARN_THRESHOLD
    ]
    if unstable:
        lines.append(f"⚠️ 불안정 피드: {', '.join(unstable)}")

    skipped = [
        name for name, info in feed_health.items()
        if info.get("consecutive_fails", 0) >= FAIL_SKIP_THRESHOLD
    ]
    if skipped:
        lines.append(f"🚫 스킵 중: {', '.join(skipped)}")

    return "\n".join(lines)


# ══════════════════════════════════════════════════════
# [v4] 피드 헬스
# ══════════════════════════════════════════════════════

def load_feed_health() -> dict:
    try:
        if FEED_HEALTH_PATH.exists():
            return json.loads(FEED_HEALTH_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save_feed_health(health: dict) -> None:
    try:
        FEED_HEALTH_PATH.write_text(json.dumps(health, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        log.warning(f"  피드 헬스 저장 실패: {e}")


def update_feed_health(health: dict, feed_name: str, fetched: int) -> None:
    """피드 수집 결과로 헬스 정보 갱신"""
    entry = health.setdefault(feed_name, {"consecutive_fails": 0, "last_success": "", "total_fetched": 0})
    if fetched > 0:
        entry["consecutive_fails"] = 0
        entry["last_success"]      = datetime.now().isoformat()
        entry["total_fetched"]     = entry.get("total_fetched", 0) + fetched
    else:
        entry["consecutive_fails"] = entry.get("consecutive_fails", 0) + 1

    fails = entry["consecutive_fails"]
    if fails == FAIL_WARN_THRESHOLD:
        log.warning(f"  [{feed_name}] 연속 {fails}회 수집 0건 — 텔레그램 경고 전송")
        send_telegram(f"⚠️ *피드 경고*\n`{feed_name}` 피드에서 연속 {fails}회 뉴스를 수집하지 못했습니다.\n피드 URL 또는 셀렉터를 점검하세요.")
    elif fails >= FAIL_SKIP_THRESHOLD:
        log.warning(f"  [{feed_name}] 연속 {fails}회 실패 — 자동 스킵 중")


def check_skip(health: dict, feed_name: str) -> bool:
    """해당 피드를 스킵해야 하면 True"""
    fails = health.get(feed_name, {}).get("consecutive_fails", 0)
    return fails >= FAIL_SKIP_THRESHOLD


# ══════════════════════════════════════════════════════
# 지수·환율 수집
# ══════════════════════════════════════════════════════

def fetch_market_indices() -> list[dict]:
    log.info("📈 지수·환율 수집 시작...")
    symbols = list(MARKET_SYMBOLS.keys())
    try:
        res = requests.get(
            "https://query1.finance.yahoo.com/v7/finance/quote",
            params={"symbols": ",".join(symbols)},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        res.raise_for_status()
        results = res.json().get("quoteResponse", {}).get("result", [])
    except Exception as e:
        log.warning(f"  지수 수집 실패: {e}")
        return []

    indices = []
    for item in results:
        symbol = item.get("symbol", "")
        name   = MARKET_SYMBOLS.get(symbol, symbol)
        price  = item.get("regularMarketPrice", 0)
        chg    = item.get("regularMarketChange", 0)
        pct    = item.get("regularMarketChangePercent", 0)
        indices.append({"name": name, "symbol": symbol, "price": price, "change": chg, "pct": pct})
        log.info(f"  {name}: {price:,.2f} ({pct:+.2f}%)")

    return indices


def _fmt_index_line(idx: dict) -> str:
    arrow = "▲" if idx["pct"] > 0 else "▼" if idx["pct"] < 0 else "━"
    return f"{arrow} *{idx['name']}*  {idx['price']:,.2f}  ({idx['pct']:+.2f}%)"


# ══════════════════════════════════════════════════════
# 이전 브리핑
# ══════════════════════════════════════════════════════

def load_last_briefing() -> dict:
    try:
        if LAST_BRIEFING_PATH.exists():
            return json.loads(LAST_BRIEFING_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning(f"  이전 브리핑 로드 실패: {e}")
    return {}


def save_last_briefing(analysis: dict) -> None:
    snapshot = {
        "timestamp":   datetime.now().isoformat(),
        "market_mood": analysis.get("market_mood", ""),
        "stance":      analysis.get("investment_advice", {}).get("stance", ""),
        "watchlist":   analysis.get("investment_advice", {}).get("watchlist", []),
    }
    try:
        LAST_BRIEFING_PATH.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("✅ 브리핑 스냅샷 저장 완료")
    except Exception as e:
        log.warning(f"  스냅샷 저장 실패: {e}")


def build_change_summary(analysis: dict, last: dict) -> str:
    if not last:
        return ""

    lines = []
    prev_time = last.get("timestamp", "")
    if prev_time:
        try:
            dt = datetime.fromisoformat(prev_time)
            lines.append(f"_전회 브리핑: {dt.strftime('%m/%d %H:%M')}_")
        except ValueError:
            pass

    prev_mood   = last.get("market_mood", "")
    curr_mood   = analysis.get("market_mood", "")
    if prev_mood and prev_mood != curr_mood:
        lines.append(f"• 시장 분위기  {prev_mood} → *{curr_mood}*")

    prev_stance = last.get("stance", "")
    curr_stance = analysis.get("investment_advice", {}).get("stance", "")
    if prev_stance and prev_stance != curr_stance:
        lines.append(f"• 투자 의견  {prev_stance} → *{curr_stance}*")

    prev_wl = set(last.get("watchlist", []))
    curr_wl = set(analysis.get("investment_advice", {}).get("watchlist", []))
    added   = curr_wl - prev_wl
    removed = prev_wl - curr_wl
    if added:
        lines.append(f"• 신규 주목  {', '.join(added)}")
    if removed:
        lines.append(f"• 제외 종목  {', '.join(removed)}")

    if len(lines) <= 1:
        return ""
    return "\n".join(lines)


# ══════════════════════════════════════════════════════
# 뉴스 수집
# ══════════════════════════════════════════════════════

def fetch_rss(feed: dict) -> list[dict]:
    try:
        parsed = feedparser.parse(feed["url"])
        articles = []
        for entry in parsed.entries[:NEWS_PER_FEED]:
            title = entry.get("title", "").strip()
            title = BeautifulSoup(title, "html.parser").get_text()
            if not title:
                continue
            articles.append({
                "title":     title,
                "source":    feed["name"],
                "category":  feed["category"],
                "link":      entry.get("link", ""),
                "published": entry.get("published", ""),
            })
        log.info(f"  {feed['name']}: {len(articles)}개 수집")
        return articles
    except Exception as e:
        log.warning(f"  {feed['name']} 수집 실패: {e}")
        return []


def fetch_naver_finance() -> list[dict]:
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}
        res = requests.get(
            "https://finance.naver.com/news/news_list.naver?mode=LSS2D&section_id=101&section_id2=258",
            headers=headers, timeout=10,
        )
        soup = BeautifulSoup(res.text, "html.parser")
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
                    "title":     title,
                    "source":    "네이버금융",
                    "category":  "국내증시",
                    "link":      "https://finance.naver.com" + a.get("href", ""),
                    "published": "",
                })
        log.info(f"  네이버금융: {len(articles)}개 수집")
        return articles
    except Exception as e:
        log.warning(f"  네이버금융 수집 실패: {e}")
        return []


def collect_all_news(health: dict) -> list[dict]:
    """전체 피드에서 뉴스 수집 + 피드 헬스 갱신"""
    log.info("📰 뉴스 수집 시작...")
    all_news = []

    for feed in RSS_FEEDS:
        name = feed["name"]

        # [v4] 연속 실패 임계 초과 시 스킵
        if check_skip(health, name):
            log.warning(f"  {name}: 연속 실패로 스킵")
            continue

        articles = fetch_naver_finance() if feed.get("is_html") else fetch_rss(feed)
        update_feed_health(health, name, len(articles))  # [v4]
        all_news.extend(articles)
        time.sleep(0.5)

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


# ══════════════════════════════════════════════════════
# Gemini AI 분석
# ══════════════════════════════════════════════════════

def analyze_with_gemini(articles: list[dict], indices: list[dict]) -> dict:
    log.info("🤖 Gemini 분석 시작...")

    news_text = "\n".join([
        f"{i+1}. [{a['category']}] {a['title']} ({a['source']})"
        for i, a in enumerate(articles)
    ])

    indices_text = ""
    if indices:
        indices_text = "\n[실시간 지수 현황]\n" + "\n".join([
            f"- {idx['name']}: {idx['price']:,.2f} ({idx['pct']:+.2f}%)"
            for idx in indices
        ]) + "\n"

    now = datetime.now()
    session = "오전 장 시작" if now.hour < 12 else "오후 장" if now.hour < 16 else "장 마감 후"

    prompt = f"""오늘 {now.strftime('%Y년 %m월 %d일')} {session} 기준 시황 데이터입니다.
{indices_text}
[주요 뉴스]
{news_text}

위 데이터를 바탕으로 개인 투자자를 위한 시황 브리핑을 아래 JSON 형식으로 작성하세요.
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
                time.sleep(2 ** attempt)
    log.error("❌ Gemini 분석 최종 실패")
    return {}


# ══════════════════════════════════════════════════════
# 텔레그램 메시지 포맷
# ══════════════════════════════════════════════════════

def format_telegram_message(
    articles: list[dict],
    analysis: dict,
    indices: list[dict],
    change_summary: str,
    ops_summary: str,
) -> list[str]:
    now = datetime.now()
    mood = analysis.get("market_mood", "혼조")
    mood_emoji = "🟢" if mood == "강세" else "🔴" if mood == "약세" else "🟡"

    stance = analysis.get("investment_advice", {}).get("stance", "관망")
    stance_emoji = {
        "적극매수": "🚀", "매수": "📈", "관망": "⏸",
        "매도": "📉", "적극매도": "🆘"
    }.get(stance, "⏸")

    # ── 메시지 1: 헤더 + 지수 현황 + 핵심 이슈 ──
    msg1 = (
        f"📊 *주식 시황 브리핑 v4*\n"
        f"_{now.strftime('%Y년 %m월 %d일 %H:%M')} 기준_\n"
        f"{'─' * 30}\n"
    )
    if indices:
        msg1 += "\n*🌐 주요 지수·환율*\n"
        for idx in indices:
            msg1 += _fmt_index_line(idx) + "\n"
        msg1 += "\n"

    msg1 += (
        f"{'─' * 30}\n"
        f"{mood_emoji} *시장 분위기: {mood}*\n"
        f"_{analysis.get('one_line', '')}_\n\n"
        f"{'─' * 30}\n"
        f"*📌 핵심 이슈*\n"
    )
    for issue in analysis.get("key_issues", []):
        msg1 += f"\n{issue.get('emoji','•')} *{issue.get('title','')}*\n{issue.get('summary','')}\n"

    # ── 메시지 2: 섹터 + 투자 조언 + 변화 요약 ──
    advice = analysis.get("investment_advice", {})
    msg2 = f"{'─' * 30}\n*📈 섹터 동향*\n"
    for s in analysis.get("sector_watch", []):
        dir_emoji = "▲" if s.get("direction") == "상승" else "▼" if s.get("direction") == "하락" else "━"
        msg2 += f"{dir_emoji} *{s.get('sector','')}* — {s.get('reason','')}\n"

    msg2 += (
        f"\n{'─' * 30}\n"
        f"*{stance_emoji} 투자 의견: {stance}*\n\n"
        f"{advice.get('short_term', '')}\n\n"
        f"⚠️ *리스크 요인*\n"
    )
    for r in advice.get("risk_factors", []):
        msg2 += f"• {r}\n"
    msg2 += "\n👀 *주목 종목/ETF*\n"
    for w in advice.get("watchlist", []):
        msg2 += f"• {w}\n"

    if change_summary:
        msg2 += f"\n{'─' * 30}\n🔄 *전회 대비 변화*\n{change_summary}\n"

    # ── 메시지 3: 뉴스 목록 + [v4] 운영 현황 ──
    msg3 = f"{'─' * 30}\n*📰 수집된 뉴스 ({len(articles)}건)*\n\n"
    for i, a in enumerate(articles[:10]):
        msg3 += f"{i+1}. {a['title']} — _{a['source']}_\n"
    msg3 += f"\n{'─' * 30}\n_{analysis.get('disclaimer', '')}_"

    if ops_summary:
        msg3 += f"\n\n{'─' * 30}\n{ops_summary}"

    return [msg1, msg2, msg3]


# ══════════════════════════════════════════════════════
# 텔레그램 전송
# ══════════════════════════════════════════════════════

def send_telegram(text: str, parse_mode: str = "Markdown") -> bool:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        res = requests.post(url, json={
            "chat_id":                  TELEGRAM_CHAT_ID,
            "text":                     text,
            "parse_mode":               parse_mode,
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
    for i, msg in enumerate(messages):
        ok = send_telegram(msg)
        log.info(f"메시지 {i+1}/{len(messages)} 전송 {'✅' if ok else '❌'}")
        if i < len(messages) - 1:
            time.sleep(1)


# ══════════════════════════════════════════════════════
# 메인
# ══════════════════════════════════════════════════════

def main():
    start = time.time()
    log.info("=" * 50)
    log.info(f"🚀 시황 브리핑 v4 시작: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log.info("=" * 50)

    if not GEMINI_API_KEY or not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log.error("❌ API 키 또는 텔레그램 토큰이 설정되지 않았습니다.")
        return

    run_record = {
        "timestamp":   datetime.now().isoformat(),
        "success":     False,
        "elapsed":     0.0,
        "news_count":  0,
        "indices_ok":  False,
        "error":       None,
    }

    try:
        # 1. 지수·환율 수집
        indices = fetch_market_indices()
        run_record["indices_ok"] = bool(indices)

        # 2. 피드 헬스 로드
        feed_health = load_feed_health()

        # 3. 이전 브리핑 로드
        last_briefing = load_last_briefing()

        # 4. 뉴스 수집 (헬스 갱신 포함)
        articles = collect_all_news(feed_health)
        run_record["news_count"] = len(articles)

        # [v4] 피드 헬스 저장 (수집 직후)
        save_feed_health(feed_health)

        if not articles:
            log.error("❌ 수집된 뉴스가 없습니다.")
            send_telegram("⚠️ 오늘 뉴스 수집에 실패했습니다. 로그를 확인하세요.")
            run_record["error"] = "no articles"
            return

        # 5. AI 분석
        analysis = analyze_with_gemini(articles, indices)
        if not analysis:
            log.error("❌ AI 분석 실패")
            send_telegram("⚠️ AI 분석에 실패했습니다. 로그를 확인하세요.")
            run_record["error"] = "gemini failed"
            return

        # 6. 요약 생성
        change_summary = build_change_summary(analysis, last_briefing)
        ops_summary    = build_ops_summary(feed_health)    # [v4]

        # 7. 텔레그램 전송
        log.info("✈️  텔레그램 전송 시작...")
        messages = format_telegram_message(articles, analysis, indices, change_summary, ops_summary)
        send_all_messages(messages)

        # 8. 상태 저장
        save_last_briefing(analysis)
        run_record["success"] = True

        elapsed = time.time() - start
        run_record["elapsed"] = round(elapsed, 1)
        log.info(f"✅ 완료! 소요시간: {elapsed:.1f}초")

    except Exception as e:
        log.exception(f"❌ 예상치 못한 오류: {e}")
        send_telegram(f"⚠️ 브리핑 생성 중 오류 발생:\n{str(e)[:200]}")
        run_record["error"] = str(e)[:200]

    finally:
        # [v4] 성공 여부와 무관하게 이력 기록
        if not run_record["elapsed"]:
            run_record["elapsed"] = round(time.time() - start, 1)
        append_run_history(run_record)
        log.info(f"📋 실행 이력 저장 완료 (success={run_record['success']})")


if __name__ == "__main__":
    main()

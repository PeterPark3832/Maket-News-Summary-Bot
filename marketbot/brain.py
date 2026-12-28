"""Gemini로 뉴스 요약하기.

AI가 하는 일은 기사를 읽고 짧게 정리하는 것뿐이다. 추천 종목은 고르지 않고 이유도 쓰지 않는다.
답을 그대로 믿지 않고, 기사나 시세에 없는 숫자가 나오면 그 문장은 버린다.
"""
from __future__ import annotations

import json
import re
import time

from . import net

BASE = "https://generativelanguage.googleapis.com/v1beta/"

RULES = """너는 한국의 개인 투자자 한 사람에게 매일 보내는 짧은 시황 메시지를 쓴다.
- 아래에 준 시세와 기사에 있는 내용만 쓴다. 기사에 없는 이유를 짐작해서 붙이지 않는다.
- 여러 기사가 함께 말하는 내용, 시장 전체에 영향을 준 내용을 먼저 고른다. 한 회사 소식은 시장을 움직였을 때만 쓴다.
- 숫자는 기사나 시세에 적힌 그대로 쓴다. 새로 계산하지 않는다.
- 사라, 팔라, 담아라 같은 의견과 종목 추천은 쓰지 않는다. 앞으로의 전망은 기사에 나온 기관의 말일 때만, 누가 말했는지와 함께 쓴다.
- 쉬운 말로 '~했습니다' 체로 쓴다. 비유, 과장, 감탄, 이모지, 긴 줄표는 쓰지 않는다.
- 영어 기사는 자연스러운 한국어로 옮긴다."""

ASK = {
    "close": "오늘 국내 증시가 왜 이렇게 움직였는지 정리해 줘.",
    "morning": "간밤 미국 증시가 왜 이렇게 움직였는지 정리해 줘. 주말이나 연휴 사이 새로 나온 소식이 있으면 함께 넣어 줘.",
}

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "시장이 어땠고 가장 큰 이유가 무엇인지 한 문장. 45자 안팎"},
        "points": {
            "type": "array",
            "description": "중요한 순서로 3개. 서로 다른 내용이어야 하고 headline 과 겹치지 않아야 한다",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "한 문장. 70자 안팎"},
                    "from": {"type": "array", "items": {"type": "string"}, "description": "근거가 된 기사 번호. 예: n3"},
                },
                "required": ["text", "from"],
            },
        },
    },
    "required": ["headline", "points"],
}

BANNED = re.compile(r"매수하세요|매도하세요|사세요|파세요|담으세요|추천합니다|추천드|매수를 권|매도를 권|—|[\U0001F300-\U0001FAFF\u2600-\u27BF]")


class BrainError(Exception):
    pass


def make_prompt(slot, market_lines, items):
    lines = [ASK[slot], "", "[시세]"] + list(market_lines) + ["", "[기사]"]
    for n, it in enumerate(items, 1):
        lines.append("n%d | %s | %s | %s | %s" % (n, it.source, it.at.strftime("%m/%d %H:%M"), it.title, it.summary[:300]))
    return "\n".join(lines)


def _call(key, model, prompt):
    body = {
        "systemInstruction": {"parts": [{"text": RULES}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": SCHEMA,
                             "thinkingConfig": {"thinkingLevel": "low"}},
    }
    # 키는 주소가 아니라 머리글에 넣는다. 주소에 넣으면 오류 문구에 섞여 나올 수 있다
    r = net.post_json(BASE + "models/%s:generateContent" % model, body, {"x-goog-api-key": key},
                      timeout=60, limit=90, tries=1)
    try:
        parts = r["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (KeyError, IndexError, TypeError, AttributeError):
        text = ""
    if not text.strip():
        raise BrainError("답이 비어 있음")
    return text


def ask(settings, prompt, log=lambda text: None, wait=time.sleep):
    """(답 사전, 쓴 모델). 붐비면 작은 모델로, 그래도 안 되면 잠시 뒤 처음 모델로 한 번 더 시도한다."""
    if not settings.gemini_key:
        raise BrainError("GEMINI_API_KEY 가 없음")
    last = None
    for model, pause in ((settings.model, 0), (settings.backup_model, 3), (settings.model, 20)):
        wait(pause)
        try:
            return parse(_call(settings.gemini_key, model, prompt)), model
        except net.NetError as e:
            reason = _reason(e.body)
            last = "%s %s" % (e, reason)
            log("AI 요청 실패: %s, %s" % (model, last))
            if e.status in (401, 403) or "api key" in reason.lower():
                break  # 키 문제라 다시 해도 소용없다
        except BrainError as e:
            last = str(e)
            log("AI 답을 쓸 수 없음: %s, %s" % (model, e))
    raise BrainError(last)


def _reason(body):
    """오류 본문에서 사람이 읽을 부분만"""
    try:
        return str(json.loads(body)["error"]["message"])[:200]
    except (ValueError, KeyError, TypeError):
        return ""


def parse(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    try:
        data = json.loads(text)
    except ValueError:
        raise BrainError("형식이 맞지 않음")
    if not isinstance(data, dict) or not isinstance(data.get("points"), list):
        raise BrainError("형식이 맞지 않음")
    return data


_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%p|%|퍼센트|포인트|bp|원|달러|억|조|만)")


def _amounts(text):
    return [float(m.group(1).replace(",", "")) for m in _AMOUNT.finditer(text.replace("％", "%"))]


def _numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if x.strip(",")]


def known(value, pool):
    """value 가 자료에 있는 숫자이거나, 자료의 숫자를 반올림·버림한 값인가"""
    for x in pool:
        if abs(x - value) < 1e-9:
            return True
        for digits in (0, 1, 2):
            step = 10 ** -digits
            if abs(round(value, digits) - value) < 1e-9 and (abs(round(x, digits) - value) < 1e-9
                                                             or abs(int(x / step) * step - value) < 1e-9):
                return True
    return False


_UP, _DOWN = re.compile(r"올랐|오르|상승|반등|급등|강세"), re.compile(r"내렸|내리|하락|떨어|밀렸|밀려|급락|약세")


def _opposite(text, move):
    """지수는 내렸는데 올랐다고만 쓴 경우처럼 방향이 반대인가"""
    if move is None or abs(move) < 0.003:
        return False
    right, wrong = (_UP, _DOWN) if move > 0 else (_DOWN, _UP)
    return bool(wrong.search(text)) and not right.search(text)


def check(data, market_lines, items, move=None):
    """쓸 수 있는 문장만 남긴다: (한 줄 요약 또는 None, [(문장, [기사])]). move: 대표 지수 등락률"""
    base = _numbers(" ".join(market_lines))
    everything = base + [x for it in items for x in _numbers(it.title + " " + it.summary)]

    def fine(text, pool, longest):
        return 8 <= len(text) <= longest and not BANNED.search(text) and all(known(v, pool) for v in _amounts(text))

    headline = _tidy(data.get("headline"))
    if not fine(headline, everything, 90) or _opposite(headline, move):
        headline = None
    points = []
    for p in data["points"][:5]:
        if not isinstance(p, dict):
            continue
        text = _tidy(p.get("text"))
        refs = []
        for r in p.get("from") if isinstance(p.get("from"), list) else []:
            m = re.match(r"^n?(\d+)$", str(r).strip())
            if m and 1 <= int(m.group(1)) <= len(items) and items[int(m.group(1)) - 1] not in refs:
                refs.append(items[int(m.group(1)) - 1])
        pool = base + [x for it in refs for x in _numbers(it.title + " " + it.summary)]
        if refs and fine(text, pool, 130):
            points.append((text, refs[:2]))
    return headline, points[:3]


def _tidy(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().strip("-•· ")

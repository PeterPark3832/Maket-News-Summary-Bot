"""설정 읽기(.env)와 비밀값 가리기."""
from __future__ import annotations

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.path.join(ROOT, ".env")

# .env 에 적을 수 있는 항목
NAMES = ("GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_TOPIC_ID", "GEMINI_MODEL",
         "GEMINI_BACKUP_MODEL", "MORNING_TIME", "CLOSE_TIME", "STATE_DIR")

MODEL = "gemini-3.8-flash"
BACKUP_MODEL = "gemini-3.5-flash-lite"


def read_env(path):
    """KEY=값 형식의 파일을 읽는다. 윈도우에서 만든 파일(BOM, CRLF)과 따옴표도 처리한다."""
    out = {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        out[key] = value
    return out


def _clock(text, default):
    """'08:00' -> 480 (자정부터 몇 분째인지). 잘못 적었으면 기본값"""
    m = re.match(r"^(\d{1,2}):(\d{2})$", (text or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        text, m = default, re.match(r"^(\d{1,2}):(\d{2})$", default)
    return int(m.group(1)) * 60 + int(m.group(2))


class Settings:
    def __init__(self, env):
        self.gemini_key = env.get("GEMINI_API_KEY", "")
        self.token = env.get("TELEGRAM_TOKEN", "")
        self.chat = env.get("TELEGRAM_CHAT_ID", "")
        self.topic = env.get("TELEGRAM_TOPIC_ID", "")
        self.model = env.get("GEMINI_MODEL") or MODEL
        self.backup_model = env.get("GEMINI_BACKUP_MODEL") or BACKUP_MODEL
        self.morning = _clock(env.get("MORNING_TIME"), "08:00")
        self.close = _clock(env.get("CLOSE_TIME"), "16:00")
        self.state_dir = env.get("STATE_DIR") or os.path.join(ROOT, "state")

    def missing(self):
        """꼭 있어야 하는데 비어 있는 항목 이름"""
        need = {"TELEGRAM_TOKEN": self.token, "TELEGRAM_CHAT_ID": self.chat}
        return [k for k, v in need.items() if not v]

    def hide(self, text):
        """로그나 오류 문구에 섞여 나온 비밀값을 가린다."""
        text = str(text)
        for secret in (self.gemini_key, self.token, self.chat):
            if secret and len(secret) >= 5:
                text = text.replace(secret, "***")
        text = re.sub(r"(key=)[^&\s\"']+", r"\1***", text)
        return re.sub(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}", "***", text)


def load(path=None):
    """.env 를 읽고, 같은 이름의 환경 변수가 있으면 그 값을 우선한다."""
    env = read_env(path or ENV_FILE)
    env.update({k: os.environ[k] for k in NAMES if os.environ.get(k)})
    return Settings(env)

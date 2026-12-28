"""텔레그램으로 보내기."""
from __future__ import annotations

import json

from . import net
from .message import plain

BASE = "https://api.telegram.org/bot%s/%s"


class SendError(Exception):
    status, why = None, ""


def call(token, method, payload=None, **kw):
    try:
        r = net.post_json(BASE % (token, method), payload or {}, **kw)
    except net.NetError as e:
        why = ""
        try:
            why = json.loads(e.body).get("description", "")
        except (ValueError, AttributeError):
            pass
        err = SendError("텔레그램 %s 실패: %s %s" % (method, e, why))
        err.status, err.why = e.status, why
        raise err
    if not r.get("ok"):
        raise SendError("텔레그램 %s 실패: %s" % (method, r.get("description", "")))
    return r.get("result")


def send(settings, text, quiet=False):
    """한 통 보낸다. 꾸밈 태그가 문제면 태그를 빼고 다시 보낸다. 실패하면 SendError"""
    payload = {
        "chat_id": settings.chat,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
        "disable_notification": bool(quiet),
    }
    if settings.topic:
        payload["message_thread_id"] = int(settings.topic)
    try:
        return call(settings.token, "sendMessage", payload, timeout=30, limit=40, tries=2, pause=3)
    except SendError as e:
        if e.status != 400 or "parse" not in e.why.lower():
            raise
    payload.pop("parse_mode")
    payload["text"] = plain(text)
    return call(settings.token, "sendMessage", payload, timeout=30, limit=40, tries=2, pause=3)

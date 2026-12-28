"""인터넷 요청. 시간 제한, 재시도, 크기 제한을 여기서 한 번에 처리한다.

오류 문구에는 주소 전체를 넣지 않는다. 텔레그램 주소에는 봇 토큰이 들어 있기 때문이다.
"""
from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

AGENT = "MarketBriefBot/5 (personal use)"
MAX_BYTES = 6 * 1024 * 1024


class NetError(Exception):
    def __init__(self, message, status=None, body="", retry_after=None):
        super().__init__(message)
        self.status = status
        self.body = body
        self.retry_after = retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """비밀값이 든 요청은 다른 주소로 따라가지 않는다."""

    def redirect_request(self, *args, **kwargs):
        return None


_open_plain = urllib.request.build_opener().open
_open_strict = urllib.request.build_opener(_NoRedirect).open


def _once(url, data, headers, timeout, limit):
    host = urlsplit(url).netloc
    head = {"User-Agent": AGENT, "Accept-Encoding": "gzip"}
    head.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=head)
    opener = _open_plain if data is None and not headers else _open_strict
    start = time.monotonic()
    try:
        with opener(req, timeout=timeout) as r:
            parts, size = [], 0
            while True:
                part = r.read1(65536)
                if not part:
                    break
                size += len(part)
                if size > MAX_BYTES:
                    raise NetError("%s: 응답이 너무 큼" % host)
                if time.monotonic() - start > limit:
                    raise NetError("%s: 응답이 너무 느림" % host)
                parts.append(part)
            body = b"".join(parts)
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body
    except urllib.error.HTTPError as e:
        try:
            text = e.read(4000).decode("utf-8", "replace")
        except Exception:
            text = ""
        wait = e.headers.get("Retry-After") if e.headers else None
        raise NetError("%s: HTTP %d" % (host, e.code), e.code, text,
                       int(wait) if wait and wait.isdigit() else None)
    except NetError:
        raise
    except Exception as e:  # 이름 풀이 실패, 연결 끊김, 시간 초과 등
        reason = getattr(e, "reason", None) or e
        raise NetError("%s: 연결 실패 (%s)" % (host, type(reason).__name__))


def fetch(url, data=None, headers=None, timeout=10, limit=25, tries=3, pause=1.5):
    """성공할 때까지 tries 번 시도한다. 주소가 틀린 경우(4xx)는 다시 시도하지 않는다."""
    for n in range(1, tries + 1):
        try:
            return _once(url, data, headers, timeout, limit)
        except NetError as e:
            again = e.status is None or e.status == 429 or e.status >= 500
            if n == tries or not again:
                raise
            time.sleep(min(e.retry_after or pause * n, 20))


def get_text(url, encoding="utf-8", **kw):
    return fetch(url, **kw).decode(encoding, "replace")


def get_json(url, **kw):
    try:
        return json.loads(get_text(url, **kw))
    except ValueError:
        raise NetError("%s: 예상과 다른 응답" % urlsplit(url).netloc)


def post_json(url, payload, headers=None, **kw):
    head = {"Content-Type": "application/json"}
    head.update(headers or {})
    raw = fetch(url, data=json.dumps(payload).encode("utf-8"), headers=head, **kw)
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise NetError("%s: 예상과 다른 응답" % urlsplit(url).netloc)


def many(func, items, workers=6, limit=240):
    """여러 건을 동시에 처리한다. 실패했거나 limit 초 안에 차례가 오지 않은 건은 None"""
    stop = time.monotonic() + limit

    def safe(x):
        if time.monotonic() > stop:
            return None
        try:
            return func(x)
        except NetError:
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(safe, items))

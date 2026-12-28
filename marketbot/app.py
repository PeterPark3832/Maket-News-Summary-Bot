"""실행 흐름: 지금 보낼 때인지 보고, 글을 만들어 보내고, 보낸 뒤에 기록한다."""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from datetime import datetime

from . import advice, brief, days, message, net, settings as conf, telegram
from .store import Store

log = logging.getLogger("marketbot")

SLOTS = {"morning": "아침 시황", "close": "마감 시황"}
# 정한 시각부터 이만큼 지나도록 못 보내면 포기하고 알린다 (분)
WINDOW = {"morning": 120, "close": 150}

USAGE = """사용법: python3 market_bot.py <명령>

  setup             처음 한 번: 키와 받을 대화를 설정하고 자동 실행을 등록한다
  check             설정과 접속 상태를 점검한다
  preview close     국내 마감 시황을 화면에만 보여준다 (보내지 않음)
  preview morning   미국 마감 시황을 화면에만 보여준다 (보내지 않음)
  send close        지금 바로 보낸다 (morning 도 가능)

  tick              보낼 때가 됐으면 보낸다 (서버가 10분마다 실행)
  update            GitHub에 새 버전이 있으면 시험해 보고 바꾼다 (서버가 매시간 실행)
"""


def start_of(slot, cfg, day):
    """그날 보내기 시작할 시각 (자정부터 몇 분째인지)"""
    if slot == "morning":
        return cfg.morning
    return cfg.close + (60 if days.iso(day) in days.KRX_LATE else 0)


def due(cfg, store, moment):
    """지금 보내야 하는 글의 종류. 없으면 None"""
    day, minute = moment.date(), moment.hour * 60 + moment.minute
    if day.weekday() >= 5:
        return None
    for slot in SLOTS:
        if slot == "close" and not days.krx_open(day):
            continue
        start = start_of(slot, cfg, day)
        if start <= minute < start + WINDOW[slot] and days.iso(day) not in (
                store.get("sent", slot), store.get("skip", slot)):
            return slot
    return None


def run(slot, cfg, store, moment, force=False, send=telegram.send):
    """글을 만들어 보낸다. 보내는 데 성공했을 때만 추천 목록과 보낸 날짜를 바꾼다."""
    b = brief.make(slot, cfg, store, moment, force)
    # 기록을 저장할 수 없는 상태(디스크 가득 참 등)면 보내지 않는다. 보낸 줄 모르고 계속 보내게 되기 때문이다
    store.save()
    # 국내 휴장일 아침에는 알림음 없이 보낸다
    send(cfg, b.text, quiet=slot == "morning" and not days.krx_open(moment.date()))
    store.put(b.mood, "mood", b.market)
    if not b.result.get("frozen"):
        store.put(advice.remember(b.result), "held", b.market)
        store.put((store.get("closed", b.market, default=[]) + b.result["dropped"])[-300:], "closed", b.market)
    if slot == "morning":
        store.put(b.session, "us_session")
    if slot == "morning" or b.session == days.compact(moment.date()):
        if moment.hour * 60 + moment.minute >= start_of(slot, cfg, moment.date()):
            store.put(days.iso(moment.date()), "sent", slot)
    store.save()
    log.info("%s 보냄 (%d자)", SLOTS[slot], len(message.plain(b.text)))
    return b


def tick(cfg, moment=None, send=telegram.send):
    """10분마다 불린다. 보낼 때가 아니면 바로 끝난다."""
    moment = moment or days.now()
    slot = due(cfg, Store(cfg.state_dir), moment)
    if not slot:
        return 0
    try:
        run(slot, cfg, Store(cfg.state_dir), moment, send=send)
        return 0
    except brief.DayOff as e:
        log.info("%s 건너뜀: %s", SLOTS[slot], e)
        store = Store(cfg.state_dir)
        store.put(days.iso(moment.date()), "skip", slot)
        store.save()
        return 0
    except Exception as e:
        expected = isinstance(e, (net.NetError, brief.NotReady, telegram.SendError))
        log.error("%s 실패: %s: %s", SLOTS[slot], type(e).__name__, e, exc_info=not expected)
        warn_if_last(slot, cfg, moment, e, send)
        return 1


def warn_if_last(slot, cfg, moment, error, send):
    """그날 마지막 시도(10분 뒤면 보낼 시간이 끝남)까지 실패했을 때만 알린다."""
    end = start_of(slot, cfg, moment.date()) + WINDOW[slot]
    if end - (moment.hour * 60 + moment.minute) > 10:
        return
    why = "봇 안에서 오류가 났습니다."
    if isinstance(error, brief.NotReady):
        why = "오늘 시세가 올라오지 않았습니다. 휴장일이면 무시해도 됩니다."
    elif isinstance(error, net.NetError):
        why = "시세를 받는 곳에 접속되지 않았습니다."
    try:
        send(cfg, "%s을 보내지 못했습니다. %s\n자세한 내용은 서버의 state/bot.log 에 있습니다." % (SLOTS[slot], why))
    except telegram.SendError as e:
        log.error("실패 알림도 보내지 못함: %s", e)


# ── 기록과 잠금 ───────────────────────────────────────────


class _Safe(logging.Formatter):
    """비밀값을 가리고 한국 시각으로 적는다."""

    def __init__(self, hide):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.hide = hide

    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, days.KST).strftime("%Y-%m-%d %H:%M:%S")

    def format(self, record):
        return self.hide(super().format(record))


def setup_log(cfg, to_file):
    log.setLevel(logging.INFO)
    log.propagate = False
    for old in list(log.handlers):
        log.removeHandler(old)
        old.close()
    if to_file:
        os.makedirs(cfg.state_dir, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(os.path.join(cfg.state_dir, "bot.log"), maxBytes=500000,
                                                       backupCount=2, encoding="utf-8")
    else:
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(logging.WARNING)
    handler.setFormatter(_Safe(cfg.hide))
    log.addHandler(handler)


class Lock:
    """동시에 두 번 실행되지 않게 한다. with 로 쓰고, 잠갔는지를 돌려준다."""

    def __init__(self, cfg, wait=False):
        os.makedirs(cfg.state_dir, exist_ok=True)
        self.file, self.wait = open(os.path.join(cfg.state_dir, "lock"), "w"), wait

    def __enter__(self):
        try:
            import fcntl
        except ImportError:
            return True  # 윈도우에서 시험할 때
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | (0 if self.wait else fcntl.LOCK_NB))
            return True
        except OSError:
            return False

    def __exit__(self, *args):
        self.file.close()


# ── 명령 ─────────────────────────────────────────────────


def main(argv):
    command = argv[0] if argv else ""
    slot = argv[1] if len(argv) > 1 else ""
    if command in ("setup", "check", "update"):
        from . import tools
        if command == "setup":
            return tools.setup()
        cfg = conf.load()
        setup_log(cfg, command == "update")
        return tools.check(cfg) if command == "check" else tools.update(cfg)
    if command not in ("tick", "preview", "send") or (command != "tick" and slot not in SLOTS):
        print(USAGE)
        return 2

    cfg = conf.load()
    if command == "preview":
        setup_log(cfg, False)
        print(message.plain(brief.make(slot, cfg, Store(cfg.state_dir, readonly=True), days.now(), force=True).text))
        return 0
    if cfg.missing():
        print("설정이 비어 있습니다: %s\n먼저 python3 market_bot.py setup 을 실행하세요." % ", ".join(cfg.missing()))
        return 2
    setup_log(cfg, True)
    with Lock(cfg, wait=command == "send") as free:
        if not free:
            return 0  # 앞선 실행이 아직 끝나지 않음
        if command == "tick":
            return tick(cfg)
        try:
            run(slot, cfg, Store(cfg.state_dir), days.now(), force=True)
        except Exception as e:
            log.error("%s 실패", SLOTS[slot], exc_info=True)
            print("보내지 못했습니다: %s" % cfg.hide(e))
            return 1
        print("보냈습니다.")
        return 0

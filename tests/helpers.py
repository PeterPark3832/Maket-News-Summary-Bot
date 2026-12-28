"""시험에 쓰는 가짜 자료. 인터넷에 접속하지 않는다."""
import random
from datetime import date, datetime, timedelta

from marketbot import days, picks


def at(text):
    """'2027-01-05 16:00' -> 한국 시각"""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=days.KST)


def trading_days(last, count, is_open=days.krx_open):
    """last(포함)까지 거래일 count 개: ['20261228', ...]"""
    out, day = [], last
    while len(out) < count:
        if is_open(day):
            out.append(days.compact(day))
        day -= timedelta(days=1)
    return out[::-1]


def walk(seed, last=date(2026, 12, 28), count=170, daily=0.001, shake=0.01, start=10000.0, is_open=days.krx_open):
    """하루 평균 daily 만큼 오르고 shake 만큼 흔들리는 가짜 일별 시세"""
    rnd, close = random.Random(seed), [start]
    while len(close) < count:
        close.append(close[-1] * (1 + daily + rnd.uniform(-shake, shake)))
    return picks.Bars(trading_days(last, count, is_open), close, value=[2e10] * count, foreign=[30.0] * count)
"""날짜, 휴장일, 주요 일정.

출처 (2026-12-28 확인)
- 한국 휴장일: 한국거래소 휴장일 목록, 우주항공청 2027년 월력요항
- 미국 휴장일: NYSE Group 2027~2028 Holiday and Early Closings Calendar
- 금통위: 한국은행 2026-10-29 보도자료 / FOMC: 연준 2026-11-12 발표(10월 회의는 금리 결정 없음)
- 미국 물가·고용: BLS 2027 발표 일정

해마다 12월에 다음 해 날짜를 추가해야 한다. 빠뜨려도 휴장 여부는 실제 시세 날짜로
다시 확인하므로 봇은 계속 돌고, 메시지로 추가할 때가 됐다고 알려 준다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WEEK = "월화수목금토일"

KRX_CLOSED = {
    "2026-12-25": "성탄절", "2026-12-31": "연말 휴장",
    "2027-01-01": "신정", "2027-02-08": "설 연휴", "2027-02-09": "설 대체공휴일", "2027-03-01": "삼일절",
    "2027-05-03": "노동절 대체공휴일", "2027-05-05": "어린이날", "2027-05-13": "부처님오신날",
    "2027-07-19": "제헌절 대체공휴일", "2027-08-16": "광복절 대체공휴일", "2027-09-14": "추석 연휴",
    "2027-09-15": "추석", "2027-09-16": "추석 연휴", "2027-10-04": "개천절 대체공휴일",
    "2027-10-11": "한글날 대체공휴일", "2027-12-27": "성탄절 대체공휴일", "2027-12-31": "연말 휴장",
}
# 한 시간 늦게 끝나는 날 (수능일)
KRX_LATE = {"2027-11-18": "수능일"}

NYSE_CLOSED = {
    "2026-12-25": "성탄절",
    "2027-01-01": "새해 첫날", "2027-01-18": "마틴 루서 킹의 날", "2027-02-15": "대통령의 날",
    "2027-03-26": "성금요일", "2027-05-31": "메모리얼 데이", "2027-06-18": "준틴스", "2027-07-05": "독립기념일",
    "2027-09-06": "노동절", "2027-11-25": "추수감사절", "2027-12-24": "성탄절",
    "2028-01-17": "마틴 루서 킹의 날", "2028-02-21": "대통령의 날", "2028-04-14": "성금요일",
    "2028-05-29": "메모리얼 데이", "2028-06-19": "준틴스", "2028-07-04": "독립기념일",
    "2028-09-04": "노동절", "2028-11-23": "추수감사절", "2028-12-25": "성탄절",
}

# 이 해까지는 위 목록에 한국 휴장일이 들어 있다
KRX_YEARS = {2026, 2027}

BOK = ["2027-01-14", "2027-02-25", "2027-04-09", "2027-05-27", "2027-07-15", "2027-08-26", "2027-10-15", "2027-11-25"]
# 회의 둘째 날(미국 날짜). 결과는 오후 2시(현지)에 나온다
FOMC = ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17", "2028-01-26"]
# 오전 8시 30분(현지) 발표
CPI = ["2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10", "2027-07-14",
       "2027-08-11", "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10"]
JOBS = ["2027-01-08", "2027-02-05", "2027-03-05", "2027-04-02", "2027-05-07", "2027-06-04", "2027-07-02",
        "2027-08-06", "2027-09-03", "2027-10-08", "2027-11-05", "2027-12-03"]
# 그 밖에 알아 둘 날
EXTRA = {"2027-01-04": "국내 증시 오전 10시 개장 (새해 첫 거래일)"}


def now():
    return datetime.now(KST)


def iso(day):
    return day.strftime("%Y-%m-%d")


def compact(day):
    return day.strftime("%Y%m%d")


def parse(text):
    text = str(text).replace("-", "")
    return date(int(text[:4]), int(text[4:6]), int(text[6:8]))


def short(day):
    """12/28(월)"""
    return "%d/%d(%s)" % (day.month, day.day, WEEK[day.weekday()])


def krx_open(day):
    return day.weekday() < 5 and iso(day) not in KRX_CLOSED


def nyse_open(day):
    return day.weekday() < 5 and iso(day) not in NYSE_CLOSED


def last_close(moment):
    """가장 최근에 끝난 국내 장의 날짜"""
    day = moment.date()
    end = 16 * 60 + 30 if iso(day) in KRX_LATE else 15 * 60 + 30
    if moment.hour * 60 + moment.minute < end:
        day -= timedelta(days=1)
    while not krx_open(day):
        day -= timedelta(days=1)
    return day


def last_us_session(moment):
    """가장 최근에 끝난 미국 장의 날짜. 미국 장은 한국 시각으로 다음 날 새벽 5~6시에 끝난다."""
    day = moment.date() - timedelta(days=1 if moment.hour >= 6 else 2)
    while not nyse_open(day):
        day -= timedelta(days=1)
    return day


def _nth_sunday(year, month, n):
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def us_summer(day):
    """미국 서머타임 기간인가 (3월 둘째 일요일 ~ 11월 첫째 일요일)"""
    return _nth_sunday(day.year, 3, 2) <= day < _nth_sunday(day.year, 11, 1)


def from_new_york(day, hour, minute=0):
    """뉴욕 시각을 한국 시각으로"""
    offset = 13 if us_summer(day) else 14
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=KST) + timedelta(hours=offset)


def _expiry(year, month):
    """한국 선물·옵션 동시만기: 둘째 목요일, 휴장이면 그 전 거래일"""
    first = date(year, month, 1)
    day = first + timedelta(days=(3 - first.weekday()) % 7 + 7)
    while not krx_open(day):
        day -= timedelta(days=1)
    return day


def events(moment, days=7):
    """앞으로 며칠 안의 일정: [(한국 시각, 문구)] 시간순"""
    start, end = moment, moment + timedelta(days=days)
    out = []

    def add(when, text):
        if start < when <= end:
            out.append((when, text))

    def at(text, hour, minute=0):
        d = parse(text)
        return datetime(d.year, d.month, d.day, hour, minute, tzinfo=KST)

    for d in BOK:
        add(at(d, 10), "한국은행 기준금리 결정")
    for d in FOMC:
        add(from_new_york(parse(d), 14), "미국 기준금리 결정(FOMC)")
    for d in CPI:
        add(from_new_york(parse(d), 8, 30), "미국 소비자물가 발표")
    for d in JOBS:
        add(from_new_york(parse(d), 8, 30), "미국 고용보고서 발표")
    for d, why in KRX_CLOSED.items():
        add(at(d, 9), "국내 증시 휴장 (%s)" % why)
    for d, why in NYSE_CLOSED.items():
        add(from_new_york(parse(d), 9, 30), "미국 증시 휴장 (%s)" % why)
    for d, why in KRX_LATE.items():
        add(at(d, 10), "국내 증시 1시간 늦게 개장·마감 (%s)" % why)
    for d, text in EXTRA.items():
        add(at(d, 10), text)
    for m in (3, 6, 9, 12):
        for year in {start.year, end.year}:
            d = _expiry(year, m)
            add(at(iso(d), 9), "국내 선물·옵션 동시만기")
    out.sort(key=lambda x: x[0])
    return out


def needs_new_year(moment):
    """내년 휴장일을 아직 넣지 않은 채 연말이 되었나"""
    return moment.month == 12 and moment.day >= 10 and moment.year + 1 not in KRX_YEARS

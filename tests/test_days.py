import unittest
from datetime import date

from marketbot import days
from .helpers import at


class Holidays(unittest.TestCase):
    def test_krx(self):
        self.assertFalse(days.krx_open(date(2026, 12, 31)))  # 연말 휴장
        self.assertFalse(days.krx_open(date(2027, 1, 1)))
        self.assertFalse(days.krx_open(date(2027, 2, 9)))  # 설 대체공휴일
        self.assertFalse(days.krx_open(date(2027, 1, 2)))  # 토요일
        self.assertTrue(days.krx_open(date(2027, 1, 4)))
        self.assertTrue(days.krx_open(date(2027, 11, 18)))  # 수능일은 늦게 열 뿐 열린다

    def test_last_close(self):
        self.assertEqual(days.last_close(at("2026-12-28 16:00")), date(2026, 12, 28))
        self.assertEqual(days.last_close(at("2026-12-28 15:00")), date(2026, 12, 24))  # 성탄절과 주말
        self.assertEqual(days.last_close(at("2027-01-01 12:00")), date(2026, 12, 30))
        self.assertEqual(days.last_close(at("2027-01-04 09:00")), date(2026, 12, 30))
        self.assertEqual(days.last_close(at("2027-11-18 16:00")), date(2027, 11, 17))  # 수능일은 16:30에 끝난다

    def test_last_us_session(self):
        self.assertEqual(days.last_us_session(at("2026-12-28 08:00")), date(2026, 12, 24))  # 성탄절과 주말
        self.assertEqual(days.last_us_session(at("2026-12-29 08:00")), date(2026, 12, 28))
        self.assertEqual(days.last_us_session(at("2026-12-29 05:00")), date(2026, 12, 24))  # 아직 장중
        self.assertEqual(days.last_us_session(at("2027-01-19 08:00")), date(2027, 1, 15))  # 마틴 루서 킹의 날


class Clock(unittest.TestCase):
    def test_new_york(self):
        # 서머타임이 아닐 때 14시간, 서머타임이면 13시간 차이
        self.assertEqual(days.from_new_york(date(2027, 1, 13), 8, 30), at("2027-01-13 22:30"))
        self.assertEqual(days.from_new_york(date(2027, 3, 12), 8, 30), at("2027-03-12 22:30"))
        self.assertEqual(days.from_new_york(date(2027, 3, 15), 8, 30), at("2027-03-15 21:30"))
        self.assertEqual(days.from_new_york(date(2027, 7, 28), 14), at("2027-07-29 03:00"))
        self.assertEqual(days.from_new_york(date(2027, 11, 8), 8, 30), at("2027-11-08 22:30"))

    def test_events(self):
        rows = days.events(at("2026-12-28 16:00"))
        self.assertEqual([t for _, t in rows], [
            "국내 증시 휴장 (연말 휴장)", "국내 증시 휴장 (신정)", "미국 증시 휴장 (새해 첫날)",
            "국내 증시 오전 10시 개장 (새해 첫 거래일)"])
        self.assertEqual(days.events(at("2027-01-14 10:01"), 1), [])  # 이미 지난 일정은 빼기

    def test_expiry_moves_before_holiday(self):
        self.assertEqual(days._expiry(2027, 3), date(2027, 3, 11))
        self.assertEqual(days._expiry(2027, 9), date(2027, 9, 9))

    def test_reminder_to_add_next_year(self):
        self.assertFalse(days.needs_new_year(at("2026-12-28 16:00")))
        self.assertTrue(days.needs_new_year(at("2027-12-10 16:00")))


if __name__ == "__main__":
    unittest.main()
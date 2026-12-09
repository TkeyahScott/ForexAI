# ==========================================
# FOREXAI: ACCOUNT STATE TESTS
# ==========================================

# Tests the daily loss arithmetic with made-up deals, so
# MetaTrader 5 does not need to be running.
#
# Run from the project root with:
#   python -m risk_management.tests.test_account_state

import math
import unittest
from types import SimpleNamespace

import pandas as pd

from config import strategy_config as cfg
from risk_management.account_state import (
    assumed_position_risk,
    daily_loss_from,
    forex_day_start,
    realized_result_since
)


def utc(text):
    return pd.Timestamp(text, tz="UTC")


def deal(time, profit, type=1, commission=0.0, swap=0.0, fee=0.0):
    """A deal stamped with a plain UTC time."""

    return SimpleNamespace(
        time=int(utc(time).timestamp()),
        type=type, profit=profit, commission=commission,
        swap=swap, fee=fee
    )


def convert(timestamps):
    """Stand-in for the real conversion: treat times as UTC."""

    return list(pd.to_datetime(list(timestamps), unit="s", utc=True))


# ==========================================
# THE TRADING DAY
# ==========================================

class TestForexDayStart(unittest.TestCase):

    def test_winter_morning(self):
        # 13:00 UTC in January is 08:00 in New York. The day began
        # at 17:00 the evening before, which is 22:00 UTC.
        self.assertEqual(
            forex_day_start("2026-01-14 13:00"), utc("2026-01-13 22:00")
        )

    def test_winter_after_the_rollover(self):
        # 23:00 UTC is 18:00 in New York, after the 17:00 rollover.
        self.assertEqual(
            forex_day_start("2026-01-14 23:00"), utc("2026-01-14 22:00")
        )

    def test_summer_uses_the_daylight_saving_offset(self):
        # 17:00 in New York is 21:00 UTC while the US is on summer time.
        self.assertEqual(
            forex_day_start("2026-07-08 13:00"), utc("2026-07-07 21:00")
        )

    def test_right_on_the_rollover(self):
        self.assertEqual(
            forex_day_start("2026-01-14 22:00"), utc("2026-01-14 22:00")
        )

    def test_day_of_the_spring_clock_change(self):
        # Sunday 8 March 2026: US clocks go forward at 2am. Monday
        # 01:00 UTC is Sunday 21:00 in New York (summer time).
        self.assertEqual(
            forex_day_start("2026-03-09 01:00"), utc("2026-03-08 21:00")
        )

    def test_a_time_without_a_zone_is_taken_as_utc(self):
        self.assertEqual(
            forex_day_start(pd.Timestamp("2026-01-14 13:00")),
            utc("2026-01-13 22:00")
        )


# ==========================================
# TODAY'S RESULT
# ==========================================

DAY_START = utc("2026-01-13 22:00")


class TestRealizedResult(unittest.TestCase):

    def test_adds_profit_commission_and_swap(self):
        deals = [
            deal("2026-01-14 09:00", profit=-30.0, commission=-1.5, swap=-0.5),
            deal("2026-01-14 10:00", profit=60.0, commission=-1.5, fee=-0.2)
        ]

        self.assertAlmostEqual(
            realized_result_since(deals, DAY_START, convert),
            -30 - 1.5 - 0.5 + 60 - 1.5 - 0.2
        )

    def test_ignores_deals_from_before_the_day_began(self):
        deals = [
            deal("2026-01-13 21:59", profit=-500.0),
            deal("2026-01-14 09:00", profit=-30.0)
        ]

        self.assertAlmostEqual(
            realized_result_since(deals, DAY_START, convert), -30.0
        )

    def test_a_deal_at_the_exact_start_counts(self):
        deals = [deal("2026-01-13 22:00", profit=-10.0)]

        self.assertAlmostEqual(
            realized_result_since(deals, DAY_START, convert), -10.0
        )

    def test_deposits_and_withdrawals_are_not_trading(self):
        deals = [
            deal("2026-01-14 09:00", profit=1000.0, type=2),   # deposit
            deal("2026-01-14 10:00", profit=-30.0, type=0)
        ]

        self.assertAlmostEqual(
            realized_result_since(deals, DAY_START, convert), -30.0
        )

    def test_deals_without_a_fee_field_still_work(self):
        plain = SimpleNamespace(
            time=int(utc("2026-01-14 09:00").timestamp()),
            type=1, profit=-20.0, commission=-1.0, swap=0.0
        )

        self.assertAlmostEqual(
            realized_result_since([plain], DAY_START, convert), -21.0
        )

    def test_no_deals(self):
        self.assertEqual(realized_result_since([], DAY_START, convert), 0.0)


class TestDailyLoss(unittest.TestCase):

    def test_a_loss_is_positive(self):
        self.assertAlmostEqual(daily_loss_from(-50.0, -10.0), 60.0)

    def test_no_activity_is_a_plain_zero(self):
        # A negative zero would print as "-0.00".
        result = daily_loss_from(0.0, 0.0)

        self.assertEqual(result, 0.0)
        self.assertEqual(math.copysign(1, result), 1.0)
        self.assertEqual(f"{result:.2f}", "0.00")

    def test_a_profitable_day_is_zero(self):
        self.assertEqual(daily_loss_from(80.0, 5.0), 0.0)

    def test_open_trades_in_the_red_count(self):
        # Closed trades are ahead by 20 but an open trade is down 70.
        self.assertAlmostEqual(daily_loss_from(20.0, -70.0), 50.0)

    def test_open_profit_offsets_a_closed_loss(self):
        self.assertAlmostEqual(daily_loss_from(-40.0, 25.0), 15.0)


class TestAssumedRisk(unittest.TestCase):

    def test_uses_the_normal_risk_per_trade(self):
        self.assertAlmostEqual(
            assumed_position_risk(3000.0), 3000.0 * cfg.RISK_PERCENTAGE / 100
        )


if __name__ == "__main__":
    unittest.main()
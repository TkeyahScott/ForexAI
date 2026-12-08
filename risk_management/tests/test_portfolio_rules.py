# ==========================================
# FOREXAI: PORTFOLIO RULES TESTS
# ==========================================

# Tests the account-level risk limits with plain numbers, so
# MetaTrader 5 does not need to be running.
#
# Run from the project root with:
#   python -m risk_management.tests.test_portfolio_rules

import unittest
from unittest.mock import patch

from config import risk_config as rcfg
from risk_management.portfolio_rules import (
    check_portfolio_limits,
    currency_sides,
    exposure_counts,
    split_currencies
)


def trade(symbol="EURUSD", direction="BUY", risk=30.0):
    return {"symbol": symbol, "direction": direction, "risk_money": risk}


def check(new, open_positions=(), balance=3000.0, daily_loss=0.0):
    return check_portfolio_limits(
        new, list(open_positions), balance, daily_loss
    )


def failed(result):
    return {c["code"] for c in result["checks"] if not c["passed"]}


# ==========================================
# CURRENCIES
# ==========================================

class TestCurrencies(unittest.TestCase):

    def test_splits_a_pair(self):
        self.assertEqual(split_currencies("EURUSD"), ("EUR", "USD"))
        self.assertEqual(split_currencies("usdjpy"), ("USD", "JPY"))

    def test_broker_suffixes_are_ignored(self):
        self.assertEqual(split_currencies("EURUSD.m"), ("EUR", "USD"))
        self.assertEqual(split_currencies("GBPJPY-ECN"), ("GBP", "JPY"))

    def test_unreadable_symbols_are_refused(self):
        for symbol in ("EUR", "", "12345"):
            with self.assertRaises(ValueError):
                split_currencies(symbol)

    def test_buy_is_long_base_and_short_quote(self):
        self.assertEqual(
            currency_sides("EURUSD", "BUY"),
            [("EUR", "long"), ("USD", "short")]
        )

    def test_sell_is_short_base_and_long_quote(self):
        self.assertEqual(
            currency_sides("EURUSD", "SELL"),
            [("EUR", "short"), ("USD", "long")]
        )

    def test_bad_direction_is_refused(self):
        with self.assertRaises(ValueError):
            currency_sides("EURUSD", "HOLD")

    def test_different_pairs_can_add_up_to_one_bet(self):
        # BUY EURUSD and SELL USDCHF are both short the US dollar.
        counts = exposure_counts([
            trade("EURUSD", "BUY"),
            trade("USDCHF", "SELL")
        ])

        self.assertEqual(counts[("USD", "short")], 2)
        self.assertEqual(counts[("EUR", "long")], 1)
        self.assertEqual(counts[("CHF", "long")], 1)
        self.assertEqual(counts[("USD", "long")], 0)


# ==========================================
# THE FOUR CHECKS
# ==========================================

class TestAllowedTrades(unittest.TestCase):

    def test_first_trade_is_allowed(self):
        result = check(trade())

        self.assertTrue(result["allowed"])
        self.assertEqual(result["reasons"], [])

    def test_every_result_lists_all_four_checks(self):
        result = check(trade())

        self.assertEqual(
            [c["code"] for c in result["checks"]],
            ["MAX_OPEN_TRADES", "CURRENCY_EXPOSURE",
             "TOTAL_RISK", "DAILY_LOSS"]
        )

        self.assertTrue(all(c["message"] for c in result["checks"]))


class TestOpenTradeLimit(unittest.TestCase):

    def test_blocked_when_the_limit_is_reached(self):
        # Three unrelated trades are open (limit is 3).
        open_positions = [
            trade("EURUSD", "BUY", 20),
            trade("GBPJPY", "SELL", 20),
            trade("AUDCAD", "BUY", 20)
        ]

        result = check(trade("USDCHF", "BUY", 10), open_positions)

        self.assertIn("MAX_OPEN_TRADES", failed(result))
        self.assertFalse(result["allowed"])

    def test_allowed_just_below_the_limit(self):
        open_positions = [
            trade("EURUSD", "BUY", 20),
            trade("GBPJPY", "SELL", 20)
        ]

        result = check(trade("AUDCAD", "BUY", 10), open_positions)

        self.assertNotIn("MAX_OPEN_TRADES", failed(result))

    def test_limit_comes_from_config(self):
        open_positions = [trade("EURUSD", "BUY", 10)]

        with patch.object(rcfg, "MAX_OPEN_TRADES", 1):
            result = check(trade("GBPJPY", "SELL", 10), open_positions)

        self.assertIn("MAX_OPEN_TRADES", failed(result))


class TestCurrencyExposure(unittest.TestCase):

    def usd_short_book(self):
        # Two different pairs, both short the US dollar.
        return [trade("EURUSD", "BUY", 20), trade("GBPUSD", "BUY", 20)]

    def test_third_trade_short_the_same_currency_is_refused(self):
        result = check(trade("AUDUSD", "BUY", 10), self.usd_short_book())

        self.assertIn("CURRENCY_EXPOSURE", failed(result))

        message = next(
            c["message"] for c in result["checks"]
            if c["code"] == "CURRENCY_EXPOSURE"
        )

        self.assertIn("short USD", message)

    def test_a_trade_leaning_the_other_way_is_allowed(self):
        # SELL AUDUSD is long USD, which offsets the book.
        result = check(trade("AUDUSD", "SELL", 10), self.usd_short_book())

        self.assertNotIn("CURRENCY_EXPOSURE", failed(result))

    def test_the_other_currency_of_the_pair_counts_too(self):
        # BUY EURJPY is long EUR. Two trades are already long EUR.
        book = [trade("EURUSD", "BUY", 10), trade("EURGBP", "BUY", 10)]

        result = check(trade("EURJPY", "BUY", 10), book)

        self.assertIn("CURRENCY_EXPOSURE", failed(result))

    def test_unrelated_currencies_are_fine(self):
        result = check(
            trade("AUDNZD", "BUY", 10), self.usd_short_book()
        )

        self.assertNotIn("CURRENCY_EXPOSURE", failed(result))


class TestTotalRisk(unittest.TestCase):

    # Balance 3000 and a 3% limit give 90 of total risk.

    def test_blocked_when_the_total_goes_over(self):
        result = check(
            trade("AUDCAD", "BUY", 40), [trade("EURJPY", "SELL", 60)]
        )

        self.assertIn("TOTAL_RISK", failed(result))

    def test_exactly_on_the_limit_is_allowed(self):
        result = check(
            trade("AUDCAD", "BUY", 30), [trade("EURJPY", "SELL", 60)]
        )

        self.assertNotIn("TOTAL_RISK", failed(result))

    def test_a_larger_balance_gives_more_room(self):
        result = check(
            trade("AUDCAD", "BUY", 40),
            [trade("EURJPY", "SELL", 60)],
            balance=10000.0
        )

        self.assertNotIn("TOTAL_RISK", failed(result))


class TestDailyLoss(unittest.TestCase):

    # Balance 3000 and a 3% limit give 90 of room for losses today.

    def test_allowed_with_no_loss_today(self):
        self.assertNotIn(
            "DAILY_LOSS", failed(check(trade(risk=30), daily_loss=0.0))
        )

    def test_blocked_when_the_trade_could_break_the_limit(self):
        # Lost 70 already, 20 of room is left, and the trade risks 30.
        result = check(trade(risk=30), daily_loss=70.0)

        self.assertIn("DAILY_LOSS", failed(result))

    def test_allowed_when_the_trade_fits_in_the_room_left(self):
        result = check(trade(risk=20), daily_loss=70.0)

        self.assertNotIn("DAILY_LOSS", failed(result))

    def test_blocked_once_the_limit_is_used_up(self):
        result = check(trade(risk=1), daily_loss=95.0)

        self.assertIn("DAILY_LOSS", failed(result))

        message = next(
            c["message"] for c in result["checks"]
            if c["code"] == "DAILY_LOSS"
        )

        # The room left never shows as a negative number.
        self.assertIn("0.00", message)


class TestSeveralFailures(unittest.TestCase):

    def test_every_failed_check_is_reported(self):
        open_positions = [
            trade("EURUSD", "BUY", 40),
            trade("GBPUSD", "BUY", 40),
            trade("AUDUSD", "BUY", 40)
        ]

        result = check(
            trade("NZDUSD", "BUY", 40), open_positions, daily_loss=80.0
        )

        self.assertFalse(result["allowed"])
        self.assertEqual(set(result["reasons"]), {
            "MAX_OPEN_TRADES", "CURRENCY_EXPOSURE",
            "TOTAL_RISK", "DAILY_LOSS"
        })


# ==========================================
# BAD INPUT
# ==========================================

class TestBadInput(unittest.TestCase):

    def test_bad_balance_is_refused(self):
        for balance in (0, -5, "3000", None):
            with self.assertRaises(ValueError):
                check(trade(), balance=balance)

    def test_bad_daily_loss_is_refused(self):
        for loss in (-1, "none", None):
            with self.assertRaises(ValueError):
                check(trade(), daily_loss=loss)

    def test_bad_trade_is_refused(self):
        bad_trades = [
            {"symbol": "EURUSD", "direction": "BUY"},
            trade(direction="HOLD"),
            trade(risk=-5),
            trade(risk=float("nan")),
            trade(risk=True),
            trade(symbol="XX")
        ]

        for bad in bad_trades:
            with self.assertRaises(ValueError, msg=str(bad)):
                check(bad)

    def test_bad_open_position_is_refused(self):
        with self.assertRaises(ValueError):
            check(trade(), [{"symbol": "EURUSD"}])


if __name__ == "__main__":
    unittest.main()
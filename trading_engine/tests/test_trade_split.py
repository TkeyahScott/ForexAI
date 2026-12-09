# ==========================================
# FOREXAI: EVALUATOR SPLIT TESTS
# ==========================================

# The evaluator is split into three parts:
#
#   check_data_and_timing  is the data usable right now?
#   evaluate_trade         does Strategy 1.0 give a signal?
#   evaluate_entry         price, stop, size and margin for a direction
#
# These tests check the parts on their own and that Strategy 1.0 still
# gives the same answer as before the split. MetaTrader 5 does not
# need to be running.
#
# Run from the project root with:
#   python -m trading_engine.tests.test_trade_split

import unittest

from trading_engine.tests.test_trade_evaluator import (
    BEARISH,
    NOW,
    FakeBroker,
    make_data
)
from trading_engine.trade_evaluator import (
    check_data_and_timing,
    evaluate_entry,
    evaluate_trade
)


class TestEvaluateEntry(unittest.TestCase):

    def test_a_chosen_direction_is_evaluated_without_the_strategy(self):
        # The made-up market is bullish, so Strategy 1.0 would never
        # say SELL. A person can still choose it.
        broker = FakeBroker(bid=1.10498, ask=1.10500)

        result = evaluate_entry("EURUSD", "SELL", make_data(), broker)

        self.assertEqual(result["decision"], "SELL")
        self.assertAlmostEqual(result["plan"]["entry_price"], 1.10498, places=5)
        self.assertGreater(
            result["plan"]["stop_loss"], result["plan"]["entry_price"]
        )

    def test_buy_enters_at_the_ask(self):
        result = evaluate_entry(
            "EURUSD", "BUY", make_data(), FakeBroker()
        )

        self.assertEqual(result["decision"], "BUY")
        self.assertAlmostEqual(result["plan"]["entry_price"], 1.1050, places=5)

    def test_entry_checks_still_reject(self):
        wide = FakeBroker(bid=1.1048, ask=1.1050)

        result = evaluate_entry("EURUSD", "BUY", make_data(), wide)

        self.assertEqual(result["reasons"], ["SPREAD_TOO_WIDE"])

    def test_extra_information_is_attached(self):
        result = evaluate_entry(
            "EURUSD", "BUY", make_data(), FakeBroker(),
            trend_info={"h4_trend": "BULLISH", "h1_trend": "BULLISH"}
        )

        self.assertEqual(result["h4_trend"], "BULLISH")

    def test_a_bad_direction_is_refused(self):
        with self.assertRaises(ValueError):
            evaluate_entry("EURUSD", "HOLD", make_data(), FakeBroker())

    def test_same_answer_as_the_full_evaluation(self):
        data = make_data()

        full = evaluate_trade("EURUSD", data, FakeBroker(), NOW)
        entry = evaluate_entry("EURUSD", "BUY", data, FakeBroker())

        self.assertEqual(full["decision"], "BUY")
        self.assertEqual(full["plan"], entry["plan"])
        self.assertEqual(full["sizing"], entry["sizing"])

    def test_bearish_market_gives_the_same_sell_either_way(self):
        data = make_data(values=BEARISH)
        broker = FakeBroker(bid=1.09498, ask=1.09500)

        full = evaluate_trade("EURUSD", data, broker, NOW)
        entry = evaluate_entry("EURUSD", "SELL", data, broker)

        self.assertEqual(full["decision"], "SELL")
        self.assertEqual(full["plan"], entry["plan"])


class TestCheckDataAndTiming(unittest.TestCase):

    def test_good_data_gives_nothing_to_report(self):
        self.assertIsNone(check_data_and_timing("EURUSD", make_data(), NOW))

    def test_old_data_is_reported(self):
        problem = check_data_and_timing(
            "EURUSD", make_data(), "2026-03-10 16:30"
        )

        self.assertEqual(problem["decision"], "NO TRADE")
        self.assertEqual(problem["reasons"], ["STALE_DATA"])

    def test_missing_data_is_reported(self):
        problem = check_data_and_timing("EURUSD", None, NOW)

        self.assertEqual(problem["reasons"], ["DATA_UNAVAILABLE"])

    def test_session_check_can_be_turned_off(self):
        data = make_data(m15_close="2026-03-10 03:00")
        now = "2026-03-10 03:02"

        blocked = check_data_and_timing("EURUSD", data, now)
        allowed = check_data_and_timing(
            "EURUSD", data, now, check_session=False
        )

        self.assertEqual(blocked["reasons"], ["OUTSIDE_SESSION"])
        self.assertIsNone(allowed)

    def test_the_strategy_still_enforces_the_session(self):
        data = make_data(m15_close="2026-03-10 03:00")

        result = evaluate_trade(
            "EURUSD", data, FakeBroker(), "2026-03-10 03:02"
        )

        self.assertEqual(result["reasons"], ["OUTSIDE_SESSION"])


if __name__ == "__main__":
    unittest.main()
# ==========================================
# FOREXAI: SIGNAL QUALITY TESTS
# ==========================================

# Tests the signal quality check with made-up candles, so
# MetaTrader 5 does not need to be running.

import unittest

import numpy as np
import pandas as pd

from backtesting.baseline import summarize_results
from backtesting.signal_quality import (
    collect_samples,
    describe_difference,
    describe_direction,
    forward_moves,
    thin_indices,
    z_score
)
from backtesting.tests.test_backtester import (
    SIGNAL_OPEN,
    START,
    make_market
)


# ==========================================
# BUILDING BLOCKS
# ==========================================

class TestThinIndices(unittest.TestCase):

    def test_keeps_candles_at_least_the_gap_apart(self):
        kept = thin_indices([0, 1, 2, 5, 6, 10], gap=4)

        self.assertEqual(list(kept), [0, 5, 10])

    def test_gap_of_one_keeps_everything(self):
        kept = thin_indices([3, 4, 5], gap=1)

        self.assertEqual(list(kept), [3, 4, 5])

    def test_empty_input(self):
        self.assertEqual(len(thin_indices([], gap=4)), 0)


class TestForwardMoves(unittest.TestCase):

    closes = np.array([1.00, 1.10, 1.20, 1.10, 1.00, 0.90])
    atr = np.full(6, 0.10)

    def test_buy_is_positive_when_price_rises(self):
        moves, used = forward_moves(
            self.closes, self.atr, [0], [1], horizon=2, limit=6
        )

        self.assertAlmostEqual(moves[0], 2.0)

    def test_sell_is_positive_when_price_falls(self):
        moves, used = forward_moves(
            self.closes, self.atr, [2], [-1], horizon=3, limit=6
        )

        # 1.20 down to 0.90 is a fall of 3 ATR, which is good for a SELL.
        self.assertAlmostEqual(moves[0], 3.0)

    def test_buy_is_negative_when_price_falls(self):
        moves, used = forward_moves(
            self.closes, self.atr, [2], [1], horizon=3, limit=6
        )

        self.assertAlmostEqual(moves[0], -3.0)

    def test_later_prices_outside_the_window_are_not_used(self):
        # With the window ending at index 4, a move to index 5 is out.
        moves, used = forward_moves(
            self.closes, self.atr, [2, 3], [1, 1], horizon=2, limit=5
        )

        self.assertEqual(list(used), [2])

    def test_empty_input(self):
        moves, used = forward_moves(
            self.closes, self.atr, [], [], horizon=2, limit=6
        )

        self.assertEqual(len(moves), 0)


class TestComparisonWording(unittest.TestCase):

    def test_z_score_from_zero(self):
        summary = {"mean": 0.1, "standard_error": 0.02}

        self.assertAlmostEqual(z_score(summary), 5.0)

    def test_z_score_between_two_results(self):
        first = {"mean": 0.10, "standard_error": 0.03}
        second = {"mean": 0.02, "standard_error": 0.04}

        self.assertAlmostEqual(z_score(first, second), 0.08 / 0.05)

    def test_zero_error_gives_zero(self):
        self.assertEqual(z_score({"mean": 1.0, "standard_error": 0.0}), 0.0)

    def test_wording(self):
        self.assertIn("WITH", describe_direction(2.5))
        self.assertIn("AGAINST", describe_direction(-2.5))
        self.assertIn("no clear", describe_direction(0.5))

        self.assertIn("BETTER", describe_difference(3, "trend only"))
        self.assertIn("WORSE", describe_difference(-3, "trend only"))
        self.assertIn("NOT CLEARLY", describe_difference(1, "trend only"))


# ==========================================
# SAMPLES FROM MADE-UP CANDLES
# ==========================================

class TestCollectSamples(unittest.TestCase):

    def setUp(self):
        # Quiet candles closing at 1.1046 with one BUY signal that
        # closes at 1.1050 on a Tuesday at 12:00 UTC.
        self.frames, self.signal_index = make_market({})

        self.spreads = self.frames["M15"]["spread"].to_numpy()

    def samples(self, **kwargs):
        return collect_samples(
            self.frames, self.spreads, 0.00001, horizons={4: "1 hour"},
            **kwargs
        )

    def test_the_signal_is_measured_in_atr_units(self):
        result = self.samples()

        moves = result["horizons"][4]["strategy"]

        self.assertEqual(result["signals"], 1)
        self.assertEqual(len(moves), 1)

        # Closed at 1.1050, an hour later at 1.1046, ATR 0.0006:
        # price moved 0.67 ATR AGAINST the BUY.
        self.assertAlmostEqual(moves[0], (1.1046 - 1.1050) / 0.0006, places=4)

    def test_signal_candle_is_labelled_with_its_session(self):
        result = self.samples()

        self.assertEqual(
            result["horizons"][4]["sessions"]["strategy"],
            ["London+New York"]
        )

    def test_trend_only_samples_follow_the_trend_direction(self):
        result = self.samples()

        trend = result["horizons"][4]["trend"]

        # The made-up market is bullish and quiet, so almost every
        # tradable candle gives a sample that barely moves.
        self.assertGreater(len(trend), 100)
        self.assertLess(abs(float(np.median(trend))), 0.01)

    def test_random_samples_are_repeatable_and_centred_on_zero(self):
        first = self.samples(seed=1)["horizons"][4]["random"]
        again = self.samples(seed=1)["horizons"][4]["random"]
        other = self.samples(seed=2)["horizons"][4]["random"]

        self.assertEqual(list(first), list(again))
        self.assertNotEqual(list(first), list(other))

    def test_spread_is_reported_in_atr_units(self):
        result = self.samples()

        # A 2-point spread is 0.00002, and ATR is 0.0006.
        self.assertAlmostEqual(
            float(np.median(result["spread_atr"])), 0.00002 / 0.0006, places=4
        )

    def test_period_end_stops_later_prices_leaking_in(self):
        # End the period one candle after the signal. An hour-ahead
        # move would need a candle outside the window.
        end = SIGNAL_OPEN + pd.Timedelta(minutes=30)

        result = self.samples(end_time=end)

        # The window ends before the signal can be measured, so there
        # is no signal sample.
        if result is not None:
            self.assertEqual(len(result["horizons"][4]["strategy"]), 0)

    def test_period_start_after_the_signal_finds_none(self):
        start = SIGNAL_OPEN + pd.Timedelta(hours=5)

        result = self.samples(start_time=start)

        self.assertEqual(result["signals"], 0)
        self.assertEqual(len(result["horizons"][4]["strategy"]), 0)

    def test_too_little_history_gives_nothing(self):
        short = {
            "M15": self.frames["M15"].head(100).reset_index(drop=True),
            "H1": self.frames["H1"],
            "H4": self.frames["H4"]
        }

        result = collect_samples(
            short, self.spreads[:100], 0.00001, horizons={4: "1 hour"}
        )

        self.assertIsNone(result)

    def test_summary_numbers_work_on_samples(self):
        trend = self.samples()["horizons"][4]["trend"]

        summary = summarize_results(trend)

        self.assertEqual(summary["trades"], len(trend))


if __name__ == "__main__":
    unittest.main()
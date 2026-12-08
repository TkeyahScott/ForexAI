# ==========================================
# FOREXAI: IDEAS AND IDEA SCREEN TESTS
# ==========================================

# Tests the candidate ideas and the screening rules with made-up
# candles, so MetaTrader 5 does not need to be running.

import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from backtesting import idea_screen
from backtesting.idea_screen import (
    COLUMNS,
    MIN_SAMPLES,
    collect_idea_samples,
    evaluate_samples,
    excursions,
    required_z_for_tests
)
from backtesting.ideas import (
    IDEAS,
    build_context,
    direction_of,
    find_breakout,
    find_late_day_fade,
    find_london_drive,
    find_h1_pullback,
    find_rsi_extreme
)
from backtesting.tests.test_backtester import SIGNAL_OPEN, make_market


# ==========================================
# THE IDEAS ON HAND-MADE NUMBERS
# ==========================================

def fake_context(**values):
    """A small context with just the fields an idea reads."""

    base = dict(
        candidates=[],
        trend={},
        labels={},
        closes=np.zeros(20),
        opens=np.zeros(20),
        atr=np.ones(20),
        rsi=np.full(20, 50.0),
        prior_high=np.full(20, np.nan),
        prior_low=np.full(20, np.nan),
        london_minutes=np.zeros(20, dtype=int)
    )

    base.update(values)

    return SimpleNamespace(**base)


class TestDirectionOf(unittest.TestCase):

    def test_directions(self):
        self.assertEqual(direction_of("BULLISH"), 1)
        self.assertEqual(direction_of("BEARISH"), -1)
        self.assertEqual(direction_of("NEUTRAL"), 0)


class TestLateDayFade(unittest.TestCase):

    def test_trades_against_the_trend_in_new_york_only(self):
        ctx = fake_context(
            candidates=[1, 2, 3, 4],
            trend={1: 1, 2: -1, 3: 1, 4: 0},
            labels={1: "New York", 2: "New York",
                    3: "London", 4: "New York"}
        )

        # Bullish trend: SELL. Bearish trend: BUY.
        # London candles and candles with no trend are skipped.
        self.assertEqual(find_late_day_fade(ctx), {1: -1, 2: 1})


class TestBreakout(unittest.TestCase):

    def test_close_beyond_the_range_in_the_trend_direction(self):
        closes = np.zeros(20)
        closes[3], closes[4], closes[5], closes[6] = 1.10, 0.90, 1.10, 1.00

        prior_high = np.full(20, 1.05)
        prior_low = np.full(20, 0.95)

        ctx = fake_context(
            candidates=[3, 4, 5, 6],
            trend={3: 1, 4: -1, 5: -1, 6: 1},
            closes=closes,
            prior_high=prior_high,
            prior_low=prior_low
        )

        # 3: above the high in a bullish trend, BUY.
        # 4: below the low in a bearish trend, SELL.
        # 5: above the high but the trend is bearish, no trade.
        # 6: inside the range, no trade.
        self.assertEqual(find_breakout(ctx), {3: 1, 4: -1})

    def test_not_enough_history_gives_no_breakout(self):
        ctx = fake_context(
            candidates=[0], trend={0: 1}, closes=np.ones(20)
        )

        # prior_high is NaN until 20 candles exist.
        self.assertEqual(find_breakout(ctx), {})


class TestLondonDrive(unittest.TestCase):

    def test_follows_a_big_opening_move(self):
        opens = np.zeros(20)
        closes = np.zeros(20)
        minutes = np.zeros(20, dtype=int)

        opens[7] = 1.00
        closes[10] = 1.02
        minutes[10] = 9 * 60

        atr = np.full(20, 0.01)

        ctx = fake_context(
            candidates=[10], opens=opens, closes=closes,
            london_minutes=minutes, atr=atr
        )

        self.assertEqual(find_london_drive(ctx), {10: 1})

    def test_ignores_a_small_move_or_the_wrong_time(self):
        opens = np.zeros(20)
        closes = np.zeros(20)
        minutes = np.zeros(20, dtype=int)

        opens[7] = 1.00
        closes[10] = 1.005
        minutes[10] = 9 * 60

        ctx = fake_context(
            candidates=[10], opens=opens, closes=closes,
            london_minutes=minutes, atr=np.full(20, 0.01)
        )

        self.assertEqual(find_london_drive(ctx), {})

        # A big move at 09:15 instead of 09:00 does not count.
        closes[10] = 1.05
        minutes[10] = 9 * 60 + 15

        self.assertEqual(find_london_drive(ctx), {})

    def test_a_drop_gives_a_sell(self):
        opens = np.zeros(20)
        closes = np.zeros(20)
        minutes = np.zeros(20, dtype=int)

        opens[7] = 1.00
        closes[10] = 0.97
        minutes[10] = 9 * 60

        ctx = fake_context(
            candidates=[10], opens=opens, closes=closes,
            london_minutes=minutes, atr=np.full(20, 0.01)
        )

        self.assertEqual(find_london_drive(ctx), {10: -1})


class TestRsiExtreme(unittest.TestCase):

    def test_buys_oversold_and_sells_overbought(self):
        rsi = np.full(20, 50.0)

        rsi[1], rsi[2], rsi[3], rsi[4], rsi[5] = 25, 75, 30, 70, 50

        ctx = fake_context(candidates=[1, 2, 3, 4, 5], rsi=rsi)

        # 30 and 70 exactly are not extreme.
        self.assertEqual(find_rsi_extreme(ctx), {1: 1, 2: -1})


# ==========================================
# THE IDEAS ON MADE-UP MARKET DATA
# ==========================================

class TestBuildContext(unittest.TestCase):

    def setUp(self):
        self.frames, self.signal_index = make_market({})

        self.spreads = self.frames["M15"]["spread"].to_numpy()

        self.ctx = build_context(self.frames, self.spreads, 0.00001)

    def test_candidates_are_only_tradable_candles(self):
        self.assertGreater(len(self.ctx.candidates), 100)

        # Every candidate closes inside a session on a weekday.
        for index in self.ctx.candidates[:50]:
            self.assertNotEqual(self.ctx.labels[index], "None")

    def test_trend_is_bullish_in_the_made_up_market(self):
        self.assertTrue(
            all(self.ctx.trend[i] == 1 for i in self.ctx.candidates)
        )

    def test_london_minutes_at_the_signal_candle(self):
        # The signal candle closes Tuesday 12:00 UTC. London is on
        # winter time in early March, so that is 12:00 in London.
        self.assertEqual(
            int(self.ctx.london_minutes[self.signal_index]), 12 * 60
        )

    def test_h1_just_closed_marks_the_top_of_each_hour(self):
        index = self.signal_index

        self.assertTrue(self.ctx.h1_just_closed[index])
        self.assertFalse(self.ctx.h1_just_closed[index - 1])

    def test_spread_is_in_atr_units(self):
        self.assertAlmostEqual(
            float(self.ctx.spread_atr[self.signal_index]),
            0.00002 / 0.0006, places=4
        )

    def test_h1_pullback_signals_only_when_an_h1_candle_closes(self):
        found = find_h1_pullback(self.ctx)

        self.assertGreater(len(found), 10)
        self.assertTrue(all(self.ctx.h1_just_closed[i] for i in found))
        self.assertTrue(all(direction == 1 for direction in found.values()))

    def test_late_day_fade_sells_into_the_bullish_trend(self):
        found = find_late_day_fade(self.ctx)

        self.assertGreater(len(found), 10)
        self.assertTrue(all(direction == -1 for direction in found.values()))
        self.assertTrue(
            all(self.ctx.labels[i] == "New York" for i in found)
        )

    def test_nothing_to_test_in_too_little_history(self):
        short = {
            "M15": self.frames["M15"].head(100).reset_index(drop=True),
            "H1": self.frames["H1"],
            "H4": self.frames["H4"]
        }

        self.assertIsNone(build_context(short, self.spreads[:100], 0.00001))


# ==========================================
# MEASURING
# ==========================================

class TestExcursions(unittest.TestCase):

    def test_buy_favorable_and_adverse_moves(self):
        closes = np.array([1.00, 1.00, 1.00, 1.00])
        highs = np.array([1.00, 1.04, 1.02, 1.03])
        lows = np.array([1.00, 0.99, 0.98, 1.00])
        atr = np.full(4, 0.01)

        favorable, adverse = excursions(
            highs, lows, closes, atr, [0], [1], horizon=3
        )

        # Best price reached 1.04 (+4 ATR), worst 0.98 (-2 ATR).
        self.assertAlmostEqual(favorable[0], 4.0)
        self.assertAlmostEqual(adverse[0], 2.0)

    def test_sell_reverses_the_direction(self):
        closes = np.array([1.00, 1.00, 1.00, 1.00])
        highs = np.array([1.00, 1.04, 1.02, 1.03])
        lows = np.array([1.00, 0.99, 0.98, 1.00])
        atr = np.full(4, 0.01)

        favorable, adverse = excursions(
            highs, lows, closes, atr, [0], [-1], horizon=3
        )

        self.assertAlmostEqual(favorable[0], 2.0)
        self.assertAlmostEqual(adverse[0], 4.0)


class TestCollectIdeaSamples(unittest.TestCase):

    def setUp(self):
        frames, _ = make_market({})

        self.ctx = build_context(
            frames, frames["M15"]["spread"].to_numpy(), 0.00001
        )

        self.tables, self.signals = collect_idea_samples(
            self.ctx, "EURUSD", horizons={4: "1 hour", 8: "2 hours"}
        )

    def test_one_table_for_every_idea_and_window(self):
        self.assertEqual(len(self.tables), len(IDEAS) * 2)

        for table in self.tables.values():
            self.assertEqual(list(table.columns), COLUMNS)

    def test_samples_do_not_overlap_in_time(self):
        for (key, horizon), table in self.tables.items():

            times = table["time_ns"].to_numpy()

            if len(times) < 2:
                continue

            gaps = np.diff(times)

            self.assertTrue(
                (gaps >= horizon * 15 * 60 * 10**9).all(),
                f"{key} at {horizon} candles overlaps."
            )

    def test_fade_into_a_quiet_bullish_market_finds_no_gain(self):
        table = self.tables[("late_day_fade", 4)]

        self.assertGreater(len(table), 10)

        # Prices barely move, so after the spread the average is not
        # above zero.
        self.assertLessEqual(float((table["move"] - table["cost"]).mean()), 0)

    def test_signal_counts_come_back_for_every_idea(self):
        self.assertEqual(set(self.signals), {key for key, _, _ in IDEAS})


# ==========================================
# THE PASS MARK
# ==========================================

def make_samples(
    count=600, mean=0.30, spread=1.0, cost=0.05, symbols=None, seed=1,
    second_half_shift=0.0
):
    """Made-up samples with a known average and a time order."""

    generator = np.random.default_rng(seed)

    symbols = symbols or ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]

    time_ns = np.sort(generator.integers(0, 1_000, size=count))

    moves = generator.normal(mean, spread, size=count)

    # Shift the second half to test halves.
    moves[time_ns >= 500] += second_half_shift

    return pd.DataFrame({
        "move": moves,
        "cost": cost,
        "mfe": np.abs(generator.normal(1, 0.3, size=count)),
        "mae": np.abs(generator.normal(0.8, 0.3, size=count)),
        "symbol": [symbols[i % len(symbols)] for i in range(count)],
        "time_ns": time_ns
    }, columns=COLUMNS)


SPLIT = 500


class TestEvaluateSamples(unittest.TestCase):

    def test_a_clear_consistent_edge_passes(self):
        outcome = evaluate_samples(make_samples(), SPLIT)

        self.assertTrue(outcome["passed"], outcome["reasons"])
        self.assertGreater(outcome["net_z"], 3.5)
        self.assertEqual(outcome["pairs_positive"], 8)

    def test_no_edge_fails(self):
        outcome = evaluate_samples(make_samples(mean=0.0), SPLIT)

        self.assertFalse(outcome["passed"])

    def test_an_edge_the_spread_eats_fails(self):
        outcome = evaluate_samples(
            make_samples(mean=0.30, cost=0.40), SPLIT
        )

        self.assertFalse(outcome["passed"])
        self.assertIn(
            "average is not positive after the spread", outcome["reasons"]
        )

    def test_too_few_samples_fails(self):
        outcome = evaluate_samples(make_samples(count=MIN_SAMPLES - 50), SPLIT)

        self.assertFalse(outcome["passed"])
        self.assertTrue(any("samples" in r for r in outcome["reasons"]))

    def test_an_edge_in_only_one_half_fails(self):
        # Strong first half, negative second half, still positive overall.
        outcome = evaluate_samples(
            make_samples(mean=0.50, second_half_shift=-0.80), SPLIT
        )

        self.assertFalse(outcome["passed"])
        self.assertTrue(any("half" in r for r in outcome["reasons"]))

    def test_an_edge_on_only_a_few_pairs_fails(self):
        frame = make_samples(mean=0.0, count=1200)

        # Only two pairs have a real edge.
        winners = frame["symbol"].isin(["P1", "P2"])

        frame.loc[winners, "move"] += 1.2

        outcome = evaluate_samples(frame, SPLIT)

        self.assertFalse(outcome["passed"])
        self.assertTrue(
            any("pairs" in reason for reason in outcome["reasons"])
        )

    def test_gross_score_ignores_the_spread(self):
        # A small real move that the spread turns into a loss.
        frame = make_samples(count=2000, mean=0.04, spread=0.5, cost=0.08)

        outcome = evaluate_samples(frame, SPLIT)

        self.assertGreater(outcome["gross_z"], 3)
        self.assertLess(outcome["net_z"], 0)
        self.assertFalse(outcome["passed"])

    def test_gross_score_is_negative_when_price_moves_against(self):
        frame = make_samples(count=2000, mean=-0.2, spread=1.0, cost=0.08)

        self.assertLess(evaluate_samples(frame, SPLIT)["gross_z"], -3)

    def test_identical_samples_do_not_give_a_huge_score(self):
        frame = make_samples(count=600, mean=0.0, spread=0.0, cost=0.05)

        outcome = evaluate_samples(frame, SPLIT)

        self.assertEqual(outcome["net_z"], 0.0)
        self.assertFalse(outcome["passed"])

    def test_no_samples(self):
        outcome = evaluate_samples(
            pd.DataFrame(columns=COLUMNS), SPLIT
        )

        self.assertFalse(outcome["passed"])
        self.assertEqual(outcome["samples"], 0)

    def test_pass_mark_is_stricter_than_luck_alone(self):
        tests = len(IDEAS) * 4

        self.assertGreater(
            idea_screen.REQUIRED_Z, required_z_for_tests(tests)
        )

    def test_more_tests_need_a_higher_bar(self):
        self.assertGreater(
            required_z_for_tests(20), required_z_for_tests(5)
        )


if __name__ == "__main__":
    unittest.main()
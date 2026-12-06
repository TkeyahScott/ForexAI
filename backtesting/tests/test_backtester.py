# ==========================================
# FOREXAI: BACKTESTER TESTS
# ==========================================

# Tests the backtester with made-up candles, so MetaTrader 5
# does not need to be running.

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from backtesting import data_loader, periods
from backtesting.backtest_broker import BacktestBroker
from backtesting.backtester import (
    align_indices,
    close_times_ns,
    compute_statistics,
    eligible_mask,
    max_concurrent_trades,
    r_multiple,
    run_symbol,
    simulate_trade
)
from backtesting.baseline import (
    RandomSignals,
    compare_to_baseline,
    entry_probability
)
from backtesting.history_store import (
    rates_to_frame,
    save_history,
    weekly_open_hours
)
from config import backtest_config as bcfg
from trading_engine import trade_evaluator
from trading_engine.trade_evaluator import _in_session, _market_closed


# ==========================================
# SHARED TEST DATA
# ==========================================

EURUSD_SPEC = {
    "digits": 5,
    "point": 0.00001,
    "trade_tick_size": 0.00001,
    "trade_tick_value": 1.0,
    "trade_tick_value_loss": 1.0,
    "volume_min": 0.01,
    "volume_max": 100.0,
    "volume_step": 0.01,
    "trade_contract_size": 100000.0,
    "trade_stops_level": 0,
    "currency_profit": "USD"
}

SPECS = {"EURUSD": EURUSD_SPEC}


# ==========================================
# TRADE SIMULATION
# ==========================================

class TestSimulateTrade(unittest.TestCase):

    def run_buy(self, bars, spread=0.0):
        opens, highs, lows, closes = (np.array(x) for x in zip(*bars))
        spreads = np.full(len(bars), spread)

        # BUY from 1.1050, stop 1.1040, target 1.1070.
        return simulate_trade(
            "BUY", 1.1050, 1.1040, 1.1070,
            opens, highs, lows, closes, spreads
        )

    def run_sell(self, bars, spread=0.0):
        opens, highs, lows, closes = (np.array(x) for x in zip(*bars))
        spreads = np.full(len(bars), spread)

        # SELL from 1.1050, stop 1.1060, target 1.1030.
        return simulate_trade(
            "SELL", 1.1050, 1.1060, 1.1030,
            opens, highs, lows, closes, spreads
        )

    # (open, high, low, close)
    QUIET = (1.1050, 1.1055, 1.1045, 1.1050)

    def test_buy_hits_take_profit(self):
        bars = [self.QUIET, self.QUIET, (1.1050, 1.1072, 1.1048, 1.1070)]

        offset, price, reason = self.run_buy(bars)

        self.assertEqual((offset, price, reason), (2, 1.1070, "TP"))

    def test_buy_hits_stop_loss(self):
        bars = [self.QUIET, (1.1050, 1.1052, 1.1038, 1.1040)]

        offset, price, reason = self.run_buy(bars)

        self.assertEqual((offset, price, reason), (1, 1.1040, "SL"))

    def test_stop_loss_wins_when_both_levels_touched(self):
        # One wide candle touches the stop-loss AND the take-profit.
        bars = [(1.1050, 1.1075, 1.1035, 1.1050)]

        _, price, reason = self.run_buy(bars)

        self.assertEqual(reason, "SL")
        self.assertEqual(price, 1.1040)

    def test_gap_through_stop_exits_at_the_worse_open(self):
        bars = [self.QUIET, (1.1020, 1.1025, 1.1015, 1.1022)]

        _, price, reason = self.run_buy(bars)

        self.assertEqual(reason, "SL")
        self.assertEqual(price, 1.1020)

    def test_sell_take_profit_needs_the_spread_too(self):
        # SELL exits at the ask. The low touches 1.1030 but the ask
        # (low + 0.0003) is still above the target, so no exit.
        bars = [(1.1050, 1.1052, 1.1030, 1.1040)]

        result = self.run_sell(bars, spread=0.0003)

        self.assertEqual(result[2], "END")

    def test_sell_take_profit_when_ask_reaches_target(self):
        bars = [(1.1050, 1.1052, 1.1026, 1.1030)]

        _, price, reason = self.run_sell(bars, spread=0.0003)

        self.assertEqual((price, reason), (1.1030, "TP"))

    def test_sell_stop_loss_uses_the_ask(self):
        # The high is 1.1058, but the ask (high + 0.0003) crosses
        # the 1.1060 stop-loss.
        bars = [(1.1050, 1.1058, 1.1045, 1.1052)]

        _, price, reason = self.run_sell(bars, spread=0.0003)

        self.assertEqual((price, reason), (1.1060, "SL"))

    def test_data_running_out_closes_the_trade(self):
        bars = [self.QUIET, (1.1050, 1.1055, 1.1045, 1.1052)]

        offset, price, reason = self.run_buy(bars)

        self.assertEqual((offset, price, reason), (1, 1.1052, "END"))

    def test_no_candles_returns_none(self):
        empty = np.array([])

        self.assertIsNone(
            simulate_trade("BUY", 1.1, 1.09, 1.12,
                           empty, empty, empty, empty, empty)
        )


class TestRMultiple(unittest.TestCase):

    def test_buy_results(self):
        # Entry 1.1050, stop 1.1041 (0.0009 of risk).
        self.assertAlmostEqual(r_multiple("BUY", 1.1050, 1.1041, 1.1068), 2.0)
        self.assertAlmostEqual(r_multiple("BUY", 1.1050, 1.1041, 1.1041), -1.0)

    def test_sell_results(self):
        self.assertAlmostEqual(r_multiple("SELL", 1.1050, 1.1059, 1.1032), 2.0)
        self.assertAlmostEqual(r_multiple("SELL", 1.1050, 1.1059, 1.1059), -1.0)

    def test_gap_loss_is_worse_than_minus_one(self):
        self.assertLess(r_multiple("BUY", 1.1050, 1.1041, 1.1030), -1.0)


# ==========================================
# NO LOOK-AHEAD
# ==========================================

class TestTimeAlignment(unittest.TestCase):

    def test_higher_timeframes_are_always_closed_candles(self):
        start = pd.Timestamp("2026-03-02 00:00", tz="UTC")

        def frame(periods, minutes):
            return pd.DataFrame({
                "time": pd.date_range(
                    start=start, periods=periods,
                    freq=f"{minutes}min", tz="UTC"
                )
            })

        m15 = frame(1000, 15)
        h1 = frame(250, 60)
        h4 = frame(63, 240)

        m15_close = close_times_ns(m15, 15)

        for higher, minutes in ((h1, 60), (h4, 240)):

            higher_close = close_times_ns(higher, minutes)
            index = align_indices(m15_close, higher_close)

            for i in range(len(m15)):

                k = index[i]

                if k < 0:
                    continue

                # The chosen candle had closed by then...
                self.assertLessEqual(higher_close[k], m15_close[i])

                # ...and the next one had not.
                if k + 1 < len(higher_close):
                    self.assertGreater(higher_close[k + 1], m15_close[i])

    def test_no_closed_candle_before_the_first_close(self):
        start = pd.Timestamp("2026-03-02 00:00", tz="UTC")

        m15 = pd.DataFrame({"time": pd.date_range(
            start=start, periods=4, freq="15min", tz="UTC")})
        h4 = pd.DataFrame({"time": pd.date_range(
            start=start, periods=2, freq="240min", tz="UTC")})

        index = align_indices(
            close_times_ns(m15, 15), close_times_ns(h4, 240)
        )

        self.assertTrue((index == -1).all())


# ==========================================
# BACKTEST BROKER
# ==========================================

class TestBacktestBroker(unittest.TestCase):

    def test_ask_is_bid_plus_spread(self):
        broker = BacktestBroker(SPECS, 3000)
        broker.set_bar(1.1050, 20)

        tick = broker.tick("EURUSD")

        self.assertAlmostEqual(tick.bid, 1.1050)
        self.assertAlmostEqual(tick.ask, 1.1052)

    def test_lot_size_rounds_down_and_never_exceeds_risk(self):
        broker = BacktestBroker(SPECS, 3000)

        sizing = broker.position_size(
            "EURUSD", "BUY", 1.1050, 1.1041, 1.0
        )

        # Risk 30. Loss per lot is 90, so 0.333 lots rounds down to 0.33.
        self.assertAlmostEqual(sizing["position_size"], 0.33)
        self.assertAlmostEqual(sizing["risk_amount"], 30.0)
        self.assertLessEqual(
            sizing["projected_trade_loss"], sizing["risk_amount"]
        )

    def test_below_minimum_lot_is_refused(self):
        broker = BacktestBroker(SPECS, 50)

        with self.assertRaises(ValueError) as caught:
            broker.position_size("EURUSD", "BUY", 1.1050, 1.1041, 1.0)

        self.assertIn("minimum", str(caught.exception).lower())

    def test_margin_is_not_modelled(self):
        broker = BacktestBroker(SPECS, 3000)

        self.assertEqual(broker.margin_required("EURUSD", "BUY", 1, 1.1), 0.0)
        self.assertEqual(broker.free_margin(), float("inf"))


# ==========================================
# STATISTICS
# ==========================================

def make_trade(r, risk=30.0, hours=1.0, start=0):
    base = pd.Timestamp("2026-03-10 12:00", tz="UTC")

    return {
        "r_multiple": r,
        "pnl_money": r * risk,
        "hours_held": hours,
        "signal_time": base + pd.Timedelta(hours=start),
        "exit_time": base + pd.Timedelta(hours=start + hours)
    }


class TestStatistics(unittest.TestCase):

    def test_known_results(self):
        results = [2, -1, 2, -1, -1]

        trades = [make_trade(r, start=i * 2) for i, r in enumerate(results)]

        stats = compute_statistics(trades, 3000.0)

        self.assertEqual(stats["trades"], 5)
        self.assertEqual(stats["wins"], 2)
        self.assertAlmostEqual(stats["win_rate"], 0.4)
        self.assertAlmostEqual(stats["expectancy_r"], 0.2)
        self.assertAlmostEqual(stats["profit_factor"], 120 / 90)
        self.assertAlmostEqual(stats["net_profit"], 30.0)

        # Balance: 3060, 3030, 3090, 3060, 3030. Worst drop is 60.
        self.assertAlmostEqual(stats["max_drawdown"], 60.0)
        self.assertEqual(stats["longest_losing_streak"], 2)

    def test_no_losses_gives_infinite_profit_factor(self):
        trades = [make_trade(2, start=i * 2) for i in range(3)]

        stats = compute_statistics(trades, 3000.0)

        self.assertEqual(stats["profit_factor"], float("inf"))
        self.assertEqual(stats["max_drawdown"], 0.0)

    def test_no_trades(self):
        self.assertEqual(compute_statistics([], 3000.0), {"trades": 0})

    def test_overlapping_trades_are_counted(self):
        trades = [
            make_trade(1, hours=5, start=0),
            make_trade(1, hours=5, start=2),
            make_trade(1, hours=1, start=10)
        ]

        self.assertEqual(max_concurrent_trades(trades), 2)

    def test_trade_closing_as_another_opens_is_not_overlap(self):
        trades = [
            make_trade(1, hours=2, start=0),
            make_trade(1, hours=2, start=2)
        ]

        self.assertEqual(max_concurrent_trades(trades), 1)


# ==========================================
# FULL REPLAY ON MADE-UP CANDLES
# ==========================================

START = pd.Timestamp("2026-01-12 00:00", tz="UTC")   # a Monday

# Latest-candle values that make Strategy 1.0 say BUY.
H4_VALUES = dict(open=1.1040, high=1.1060, low=1.1030, close=1.1050,
                 ema_20=1.1030, ema_50=1.1000, rsi_14=60.0, atr_14=0.0030)

H1_VALUES = dict(open=1.1040, high=1.1060, low=1.1030, close=1.1050,
                 ema_20=1.1040, ema_50=1.1010, rsi_14=60.0, atr_14=0.0010)

# An ordinary M15 candle that does NOT give an entry
# (it is bearish and stays above the stop-loss).
QUIET_M15 = dict(open=1.1050, high=1.1052, low=1.1045, close=1.1046,
                 ema_20=1.1040, rsi_14=60.0, atr_14=0.0006)

# A candle that pulls back to the EMA20 and reclaims it: BUY entry.
SIGNAL_M15 = dict(open=1.1030, high=1.1060, low=1.1020, close=1.1050,
                  ema_20=1.1040, rsi_14=60.0, atr_14=0.0006)

# The signal candle closes Tuesday 12:00 UTC, inside London hours.
SIGNAL_OPEN = pd.Timestamp("2026-03-10 11:45", tz="UTC")


def make_frame(periods, minutes, values):
    frame = pd.DataFrame({
        "time": pd.date_range(
            start=START, periods=periods, freq=f"{minutes}min", tz="UTC"
        )
    })

    for column, value in values.items():
        frame[column] = value

    frame["tick_volume"] = 100
    frame["spread"] = 2
    frame["real_volume"] = 0

    return frame


def make_market(extra_bars):
    """
    Build H4, H1 and M15 history with one BUY signal.

    extra_bars maps "candles after the signal" to the values
    that candle should have.
    """

    m15 = make_frame(5664, 15, QUIET_M15)

    signal_index = int((SIGNAL_OPEN - START) / pd.Timedelta(minutes=15))

    for column, value in SIGNAL_M15.items():
        m15.loc[signal_index, column] = value

    for offset, values in extra_bars.items():
        for column, value in values.items():
            m15.loc[signal_index + offset, column] = value

    frames = {
        "M15": m15,
        "H1": make_frame(1416, 60, H1_VALUES),
        "H4": make_frame(354, 240, H4_VALUES)
    }

    return frames, signal_index


# A candle whose high reaches the 1.10682 take-profit.
TARGET_BAR = dict(open=1.1050, high=1.1070, low=1.1045, close=1.1046)

# A candle whose low reaches the 1.10412 stop-loss.
STOP_BAR = dict(open=1.1050, high=1.1052, low=1.1030, close=1.1046)


def replay(frames, spread_points=None):
    broker = BacktestBroker(SPECS, 3000)

    if spread_points is None:
        spread_points = frames["M15"]["spread"].to_numpy()

    return run_symbol("EURUSD", frames, spread_points, broker, 0.00001)


class TestFullReplay(unittest.TestCase):

    def test_winning_trade(self):
        frames, signal = make_market({4: TARGET_BAR})

        result = replay(frames)

        self.assertEqual(result["signals"], 1)
        self.assertEqual(len(result["trades"]), 1)

        trade = result["trades"][0]

        self.assertEqual(trade["direction"], "BUY")
        self.assertEqual(trade["exit_reason"], "TP")

        # BUY enters at the ask: close 1.1050 plus a 2-point spread.
        self.assertAlmostEqual(trade["entry_price"], 1.10502, places=5)

        # Risked 0.0009 (1.5 x ATR), won twice that.
        self.assertAlmostEqual(trade["r_multiple"], 2.0, places=4)

        # 30 at risk gives 0.33 lots, so 1R is about 29.70.
        self.assertAlmostEqual(trade["volume"], 0.33)
        self.assertAlmostEqual(trade["pnl_money"], 59.4, places=1)

        self.assertEqual(trade["session"], "London+New York")

    def test_losing_trade(self):
        frames, signal = make_market({4: STOP_BAR})

        trade = replay(frames)["trades"][0]

        self.assertEqual(trade["exit_reason"], "SL")
        self.assertAlmostEqual(trade["r_multiple"], -1.0, places=4)
        self.assertAlmostEqual(trade["pnl_money"], -29.7, places=1)

    def test_wide_spread_signal_is_rejected_and_counted(self):
        frames, signal = make_market({4: TARGET_BAR})

        spreads = frames["M15"]["spread"].to_numpy().copy()
        spreads[signal] = 30   # 0.0003 is 33% of the stop

        result = replay(frames, spreads)

        self.assertEqual(result["signals"], 1)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["rejections"]["SPREAD_TOO_WIDE"], 1)

    def test_second_signal_while_trade_is_open_is_skipped(self):
        later_signal = dict(SIGNAL_M15)

        frames, signal = make_market({2: later_signal, 6: TARGET_BAR})

        result = replay(frames)

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["signals"], 1)

    def test_signal_outside_session_is_ignored(self):
        frames, signal = make_market({4: TARGET_BAR})

        # Move the whole signal to 03:00 UTC, when no session is open.
        m15 = frames["M15"]
        m15.loc[signal, list(SIGNAL_M15)] = list(QUIET_M15.values())

        night = int((pd.Timestamp("2026-03-10 02:45", tz="UTC") - START)
                    / pd.Timedelta(minutes=15))

        for column, value in SIGNAL_M15.items():
            m15.loc[night, column] = value

        result = replay(frames)

        self.assertEqual(result["signals"], 0)
        self.assertEqual(result["trades"], [])

    def test_too_little_history_gives_no_test_period(self):
        frames, _ = make_market({})

        short = {
            "M15": frames["M15"].head(150).reset_index(drop=True),
            "H1": frames["H1"],
            "H4": frames["H4"]
        }

        result = replay(short)

        self.assertIsNone(result["tested_from"])


# ==========================================
# HISTORY HELPERS
# ==========================================

class TestHistoryHelpers(unittest.TestCase):

    def test_rates_are_cleaned_and_trimmed(self):
        rates = pd.DataFrame({
            "time": [300, 100, 200, 200],   # unsorted, with a duplicate
            "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0,
            "tick_volume": 1, "spread": 2, "real_volume": 0
        }).to_records(index=False)

        def convert(series):
            return pd.to_datetime(series, unit="s", utc=True)

        cutoff = pd.Timestamp(150, unit="s", tz="UTC")

        frame = rates_to_frame(rates, convert, cutoff)

        seconds = [int(moment.timestamp()) for moment in frame["time"]]

        self.assertEqual(seconds, [200, 300])

    @staticmethod
    def hourly_week(first_candle):
        """Hourly candles from a weekend reopening to Friday evening."""

        first = pd.Timestamp(first_candle, tz="UTC")

        return pd.date_range(start=first, periods=120, freq="1h")

    def test_weekly_open_hours_reads_new_york_time(self):
        # Three weeks. Each reopens Sunday 22:00 UTC, which is
        # 17:00 in New York in January.
        times = (
            list(self.hourly_week("2026-01-04 22:00"))
            + list(self.hourly_week("2026-01-11 22:00"))
            + list(self.hourly_week("2026-01-18 22:00"))
        )

        hours = weekly_open_hours(pd.DataFrame({"time": times}))

        # The first week has no weekend before it, so two reopenings.
        self.assertEqual(hours, {17: 2})

    def test_weekly_open_hours_flags_a_shifted_week(self):
        # The last week reopens an hour early (21:00 UTC), as
        # happens if the clock conversion is off by an hour.
        times = (
            list(self.hourly_week("2026-01-04 22:00"))
            + list(self.hourly_week("2026-01-11 22:00"))
            + list(self.hourly_week("2026-01-18 21:00"))
        )

        hours = weekly_open_hours(pd.DataFrame({"time": times}))

        self.assertEqual(hours, {16: 1, 17: 1})


# ==========================================
# WHICH CANDLES CAN BE TRADED
# ==========================================

class TestEligibleMask(unittest.TestCase):

    def test_matches_the_evaluators_own_checks(self):
        # Two summer weeks, two weeks in a daylight-saving change,
        # and a winter week. The fast filter must agree with the
        # evaluator on every single candle.
        for start in ("2026-03-02", "2025-10-20", "2026-03-23",
                      "2026-01-12"):

            times = pd.Series(pd.date_range(
                start=start, periods=96 * 14, freq="15min", tz="UTC"
            ))

            mask = eligible_mask(times)

            for i, opened in enumerate(times):

                close_time = opened + pd.Timedelta(minutes=15)
                now = close_time + pd.Timedelta(minutes=2)

                expected = (
                    not _market_closed(now) and _in_session(close_time)
                )

                self.assertEqual(
                    bool(mask[i]), expected,
                    f"Disagreement at candle opening {opened}."
                )


# ==========================================
# DEVELOPMENT AND HOLDOUT PERIODS
# ==========================================

class TestPeriods(unittest.TestCase):

    def test_period_boundaries(self):
        boundary = pd.Timestamp(bcfg.HOLDOUT_START, tz="UTC")

        self.assertEqual(periods.resolve_period("dev"), (None, boundary))
        self.assertEqual(periods.resolve_period("holdout"), (boundary, None))
        self.assertEqual(periods.resolve_period("all"), (None, None))

    def test_unknown_period_is_refused(self):
        with self.assertRaises(ValueError):
            periods.resolve_period("everything")

    def test_only_holdout_modes_need_confirmation(self):
        self.assertFalse(periods.uses_holdout("dev"))
        self.assertTrue(periods.uses_holdout("holdout"))
        self.assertTrue(periods.uses_holdout("all"))

    def test_confirmation_is_recorded(self):
        with tempfile.TemporaryDirectory() as folder:

            log = str(Path(folder) / "holdout.log")

            with patch.object(bcfg, "HOLDOUT_LOG", log):

                self.assertEqual(periods.previous_holdout_looks(), 0)

                with patch("builtins.print"):
                    first = periods.confirm_holdout_access(
                        "holdout", ask=lambda prompt: "YES"
                    )
                    second = periods.confirm_holdout_access(
                        "holdout", ask=lambda prompt: "YES"
                    )

                self.assertTrue(first and second)
                self.assertEqual(periods.previous_holdout_looks(), 2)

    def test_anything_but_yes_keeps_the_holdout_locked(self):
        with tempfile.TemporaryDirectory() as folder:

            log = str(Path(folder) / "holdout.log")

            with patch.object(bcfg, "HOLDOUT_LOG", log):

                for answer in ("", "no", "yes", "y"):

                    with patch("builtins.print"):
                        allowed = periods.confirm_holdout_access(
                            "holdout", ask=lambda prompt, a=answer: a
                        )

                    self.assertFalse(allowed, f"'{answer}' opened it.")

                # Nothing was recorded.
                self.assertEqual(periods.previous_holdout_looks(), 0)


class TestReplayWindow(unittest.TestCase):

    def candle_time(self, offset_bars):
        return SIGNAL_OPEN + pd.Timedelta(minutes=15 * offset_bars)

    def test_trade_open_at_the_end_is_closed_without_later_prices(self):
        frames, signal = make_market({4: TARGET_BAR})

        # Without a limit the trade reaches its target on the 4th
        # candle after the signal.
        full = replay(frames)["trades"][0]
        self.assertEqual(full["exit_reason"], "TP")

        # End the period after only two more candles. The target
        # candle is never seen, so the trade is closed at the last
        # candle that is allowed.
        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001,
            end_time=self.candle_time(3)
        )

        trade = result["trades"][0]

        self.assertEqual(trade["exit_reason"], "END")
        self.assertAlmostEqual(trade["exit_price"], 1.1046)
        self.assertLess(trade["r_multiple"], 0)
        self.assertEqual(result["tested_to"], frames["M15"]["time"].iloc[signal + 2])

    def test_signal_before_the_start_is_ignored(self):
        frames, _ = make_market({4: TARGET_BAR})

        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001,
            start_time=self.candle_time(10)
        )

        self.assertEqual(result["signals"], 0)
        self.assertEqual(result["trades"], [])

    def test_signal_after_the_end_is_ignored(self):
        frames, _ = make_market({4: TARGET_BAR})

        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001,
            end_time=self.candle_time(0)
        )

        self.assertEqual(result["signals"], 0)

    def test_signal_inside_the_window_is_traded(self):
        frames, _ = make_market({4: TARGET_BAR})

        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001,
            start_time=self.candle_time(-20),
            end_time=self.candle_time(50)
        )

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["exit_reason"], "TP")


# ==========================================
# RANDOM-ENTRY BASELINE
# ==========================================

def one_row(**values):
    return pd.DataFrame([values])


BULLISH_H4_ROW = one_row(close=1.1050, ema_20=1.1030, ema_50=1.1000)
BULLISH_H1_ROW = one_row(ema_20=1.1040, ema_50=1.1010, rsi_14=60.0)
BEARISH_H1_ROW = one_row(ema_20=1.0990, ema_50=1.1000, rsi_14=40.0)
ANY_M15_ROW = one_row(open=1.1, high=1.1, low=1.1, close=1.1)


class TestRandomSignals(unittest.TestCase):

    def test_zero_probability_never_enters(self):
        source = RandomSignals(0.0, seed=1)

        results = [
            source(BULLISH_H4_ROW, BULLISH_H1_ROW, ANY_M15_ROW)
            for _ in range(200)
        ]

        self.assertTrue(all(result is None for result in results))
        self.assertEqual(source.eligible, 200)

    def test_certain_entry_gives_both_directions(self):
        source = RandomSignals(1.0, seed=7)

        signals = {
            source(BULLISH_H4_ROW, BULLISH_H1_ROW, ANY_M15_ROW)["entry_signal"]
            for _ in range(200)
        }

        self.assertEqual(signals, {"BUY", "SELL"})

    def test_same_seed_gives_the_same_choices(self):
        def choices(seed):
            source = RandomSignals(0.3, seed=seed)

            return [
                (source(BULLISH_H4_ROW, BULLISH_H1_ROW, ANY_M15_ROW) or {})
                .get("entry_signal")
                for _ in range(100)
            ]

        self.assertEqual(choices(5), choices(5))
        self.assertNotEqual(choices(5), choices(6))

    def test_trend_only_follows_the_trend(self):
        source = RandomSignals(1.0, seed=3, trend_only=True)

        signal = source(BULLISH_H4_ROW, BULLISH_H1_ROW, ANY_M15_ROW)

        self.assertEqual(signal["entry_signal"], "BUY")

    def test_trend_only_skips_disagreeing_timeframes(self):
        source = RandomSignals(1.0, seed=3, trend_only=True)

        self.assertIsNone(
            source(BULLISH_H4_ROW, BEARISH_H1_ROW, ANY_M15_ROW)
        )

        # Disagreeing candles are not counted as eligible.
        self.assertEqual(source.seen, 1)
        self.assertEqual(source.eligible, 0)

    def test_entry_probability(self):
        self.assertAlmostEqual(entry_probability(50, 1000), 0.05)
        self.assertEqual(entry_probability(5, 0), 0.0)
        self.assertEqual(entry_probability(2000, 1000), 1.0)


class TestBaselineReplay(unittest.TestCase):

    def test_baseline_trades_use_the_normal_evaluator(self):
        frames, _ = make_market({})

        original = trade_evaluator.analyze_market

        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001,
            signal_source=RandomSignals(1.0, seed=2, trend_only=True)
        )

        # The made-up market is bullish, so trend-only trades are BUYs.
        self.assertGreater(len(result["trades"]), 0)
        self.assertTrue(all(t["direction"] == "BUY" for t in result["trades"]))

        # Every entry attempt was either traded or rejected.
        self.assertEqual(
            result["signals"],
            len(result["trades"]) + sum(result["rejections"].values())
        )

        # The evaluator is put back exactly as it was.
        self.assertIs(trade_evaluator.analyze_market, original)

    def test_baseline_still_obeys_the_spread_rule(self):
        frames, _ = make_market({})

        wide = np.full(len(frames["M15"]), 30)   # 33% of the stop

        result = run_symbol(
            "EURUSD", frames, wide,
            BacktestBroker(SPECS, 3000), 0.00001,
            signal_source=RandomSignals(1.0, seed=2, trend_only=True)
        )

        self.assertEqual(result["trades"], [])
        self.assertGreater(result["rejections"]["SPREAD_TOO_WIDE"], 0)

    def test_same_seed_repeats_exactly(self):
        frames, _ = make_market({})

        def run(seed):
            return run_symbol(
                "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
                BacktestBroker(SPECS, 3000), 0.00001,
                signal_source=RandomSignals(0.05, seed=seed)
            )

        first = [(t["direction"], t["signal_time"]) for t in run(11)["trades"]]
        again = [(t["direction"], t["signal_time"]) for t in run(11)["trades"]]

        self.assertGreater(len(first), 0)
        self.assertEqual(first, again)

    def test_counts_candles_the_baseline_could_enter_on(self):
        frames, _ = make_market({})

        result = run_symbol(
            "EURUSD", frames, frames["M15"]["spread"].to_numpy(),
            BacktestBroker(SPECS, 3000), 0.00001
        )

        self.assertGreater(result["eligible_bars"], 0)
        self.assertLessEqual(result["candidates"], result["eligible_bars"])


class TestCompareToBaseline(unittest.TestCase):

    @staticmethod
    def results(win_chance, count, seed):
        """Trades that win 2R or lose 1R with a given chance."""

        generator = np.random.default_rng(seed)

        return list(generator.choice(
            [2.0, -1.0], size=count, p=[win_chance, 1 - win_chance]
        ))

    def test_same_odds_are_not_clearly_different(self):
        strategy = self.results(1 / 3, 3000, seed=1)
        baseline = [self.results(1 / 3, 3000, seed=s) for s in (2, 3, 4)]

        comparison = compare_to_baseline(strategy, baseline)

        self.assertLess(abs(comparison["z"]), 2)
        self.assertIn("NOT CLEARLY DIFFERENT", comparison["verdict"])

    def test_clearly_worse_strategy_is_called_worse(self):
        strategy = self.results(0.25, 3000, seed=1)
        baseline = [self.results(1 / 3, 3000, seed=s) for s in (2, 3)]

        comparison = compare_to_baseline(strategy, baseline)

        self.assertLess(comparison["z"], -2)
        self.assertIn("WORSE", comparison["verdict"])

    def test_clearly_better_strategy_is_called_better(self):
        strategy = self.results(0.45, 3000, seed=1)
        baseline = [self.results(1 / 3, 3000, seed=s) for s in (2, 3)]

        comparison = compare_to_baseline(strategy, baseline)

        self.assertGreater(comparison["z"], 2)
        self.assertIn("BETTER", comparison["verdict"])

    def test_no_trades_cannot_be_compared(self):
        comparison = compare_to_baseline([], [[1.0, -1.0]])

        self.assertIn("Not enough", comparison["verdict"])


# ==========================================
# DATA LOADER CACHE
# ==========================================

class TestDataLoaderCache(unittest.TestCase):

    def test_indicators_are_calculated_once_and_reused(self):
        calls = []

        def fake_pipeline(data):
            calls.append(1)
            return {symbol: {tf: frame.copy() for tf, frame in frames.items()}
                    for symbol, frames in data.items()}

        with tempfile.TemporaryDirectory() as folder:

            with patch.object(bcfg, "HISTORY_FOLDER", f"{folder}/history"), \
                 patch.object(bcfg, "PROCESSED_CACHE_FOLDER", f"{folder}/cache"), \
                 patch.object(data_loader, "process_market_data", fake_pipeline):

                # No history yet.
                self.assertIsNone(
                    data_loader.load_processed("EURUSD", log=lambda m: None)
                )

                for timeframe, minutes in (("M15", 15), ("H1", 60), ("H4", 240)):
                    save_history(
                        make_frame(10, minutes, QUIET_M15),
                        "EURUSD", timeframe
                    )

                frames, spreads = data_loader.load_processed(
                    "EURUSD", log=lambda m: None
                )

                self.assertEqual(len(calls), 1)
                self.assertEqual(len(spreads), len(frames["M15"]))

                # Second load comes from the cache.
                data_loader.load_processed("EURUSD", log=lambda m: None)
                self.assertEqual(len(calls), 1)

                # Newer history files make the cache out of date.
                newer = os.path.getmtime(
                    data_loader.history_path("EURUSD", "M15")
                ) + 100

                os.utime(
                    data_loader.history_path("EURUSD", "M15"), (newer, newer)
                )

                data_loader.load_processed("EURUSD", log=lambda m: None)
                self.assertEqual(len(calls), 2)



if __name__ == "__main__":
    unittest.main()
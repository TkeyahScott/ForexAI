# ==========================================
# FOREXAI: TRADE EVALUATOR TESTS
# ==========================================

# Tests the evaluator with fake market data and a fake
# broker, so MetaTrader 5 does not need to be running.

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from config import strategy_config as cfg
from trading_engine.trade_evaluator import (
    evaluate_trade,
    evaluate_watchlist
)


# ==========================================
# FAKE MARKET DATA
# ==========================================

# Latest-candle values that make Strategy 1.0 say BUY.
BULLISH = {
    "H4": dict(open=1.1040, high=1.1060, low=1.1030, close=1.1050,
               ema_20=1.1030, ema_50=1.1000, rsi_14=60.0, atr_14=0.0030),
    "H1": dict(open=1.1040, high=1.1060, low=1.1030, close=1.1050,
               ema_20=1.1040, ema_50=1.1010, rsi_14=60.0, atr_14=0.0010),
    "M15": dict(open=1.1030, high=1.1060, low=1.1020, close=1.1050,
                ema_20=1.1040, rsi_14=60.0, atr_14=0.0006)
}

# Latest-candle values that make Strategy 1.0 say SELL.
BEARISH = {
    "H4": dict(open=1.0960, high=1.0970, low=1.0940, close=1.0950,
               ema_20=1.0970, ema_50=1.1000, rsi_14=40.0, atr_14=0.0030),
    "H1": dict(open=1.0960, high=1.0970, low=1.0940, close=1.0950,
               ema_20=1.0960, ema_50=1.0990, rsi_14=40.0, atr_14=0.0010),
    "M15": dict(open=1.0970, high=1.0980, low=1.0940, close=1.0950,
                ema_20=1.0960, rsi_14=40.0, atr_14=0.0006)
}

ROWS = 200


def make_frame(values, last_open, minutes):
    """Build a frame of identical candles ending at last_open."""

    times = pd.date_range(
        end=last_open,
        periods=ROWS,
        freq=f"{minutes}min",
        tz="UTC"
    )

    data = {"time": times}

    for column, value in values.items():
        data[column] = [value] * ROWS

    return pd.DataFrame(data)


def make_data(m15_close="2026-03-10 13:00", values=BULLISH):
    """
    Build H4, H1 and M15 frames that line up in time.

    m15_close is when the latest M15 candle closed (UTC).
    """

    close = pd.Timestamp(m15_close, tz="UTC")

    m15_open = close - pd.Timedelta(minutes=15)
    h1_open = close.floor("h") - pd.Timedelta(hours=1)
    h4_open = close.floor("4h") - pd.Timedelta(hours=4)

    return {
        "H4": make_frame(values["H4"], h4_open, 240),
        "H1": make_frame(values["H1"], h1_open, 60),
        "M15": make_frame(values["M15"], m15_open, 15)
    }


# Two minutes after the default M15 candle closes.
NOW = "2026-03-10 13:02"


# ==========================================
# FAKE BROKER
# ==========================================

class FakeBroker:

    def __init__(
        self,
        bid=1.10498,
        ask=1.10500,
        stops_level=0,
        size_error=None,
        margin=100.0,
        free=1000.0,
        no_tick=False
    ):
        self.bid = bid
        self.ask = ask
        self.stops_level = stops_level
        self.size_error = size_error
        self.margin = margin
        self.free = free
        self.no_tick = no_tick

    def tick(self, symbol):
        if self.no_tick:
            return None
        return SimpleNamespace(bid=self.bid, ask=self.ask)

    def symbol_info(self, symbol):
        return SimpleNamespace(
            digits=5,
            point=0.00001,
            trade_stops_level=self.stops_level
        )

    def position_size(self, symbol, direction, entry, stop, risk_pct):
        if self.size_error:
            raise self.size_error
        return {
            "position_size": 0.50,
            "risk_amount": 10.0,
            "projected_trade_loss": 9.5,
            "risk_percentage": risk_pct
        }

    def margin_required(self, symbol, direction, volume, price):
        return self.margin

    def free_margin(self):
        return self.free


def evaluate(data=None, broker=None, now=NOW):
    return evaluate_trade(
        "EURUSD",
        data if data is not None else make_data(),
        broker if broker is not None else FakeBroker(),
        now
    )


# ==========================================
# APPROVED TRADES
# ==========================================

class TestApprovedTrades(unittest.TestCase):

    def test_buy_trade_approved(self):
        result = evaluate()

        self.assertEqual(result["decision"], "BUY")
        self.assertEqual(result["reasons"], [])

        plan = result["plan"]

        # BUY enters at the ask price.
        self.assertAlmostEqual(plan["entry_price"], 1.1050, places=5)
        # Stop = 1.5 x ATR (0.0006) = 0.0009 below entry.
        self.assertAlmostEqual(plan["stop_loss"], 1.1041, places=5)
        # Target = 2 x stop distance above entry.
        self.assertAlmostEqual(plan["take_profit"], 1.1068, places=5)
        self.assertAlmostEqual(plan["planned_risk_reward"], 2.0, places=2)

        self.assertEqual(result["sizing"]["position_size"], 0.50)

    def test_sell_trade_approved(self):
        broker = FakeBroker(bid=1.09498, ask=1.09500)

        result = evaluate(make_data(values=BEARISH), broker)

        self.assertEqual(result["decision"], "SELL")

        plan = result["plan"]

        # SELL enters at the bid price.
        self.assertAlmostEqual(plan["entry_price"], 1.09498, places=5)
        self.assertAlmostEqual(plan["stop_loss"], 1.09588, places=5)
        self.assertAlmostEqual(plan["take_profit"], 1.09318, places=5)

    def test_net_risk_reward_is_lower_than_planned(self):
        plan = evaluate()["plan"]

        self.assertLess(
            plan["net_risk_reward"],
            plan["planned_risk_reward"]
        )


# ==========================================
# STRATEGY REASONS
# ==========================================

class TestStrategyReasons(unittest.TestCase):

    def test_h4_neutral(self):
        data = make_data()
        data["H4"]["ema_20"] = 1.0990   # below EMA50 but close is above

        result = evaluate(data)

        self.assertEqual(result["decision"], "NO TRADE")
        self.assertEqual(result["reasons"], ["H4_NEUTRAL"])

    def test_h1_neutral(self):
        data = make_data()
        data["H1"]["rsi_14"] = 45.0

        self.assertEqual(evaluate(data)["reasons"], ["H1_NEUTRAL"])

    def test_higher_timeframes_disagree(self):
        data = make_data()
        data["H1"]["ema_20"] = 1.0990
        data["H1"]["ema_50"] = 1.1000
        data["H1"]["rsi_14"] = 40.0

        self.assertEqual(evaluate(data)["reasons"], ["HTF_DISAGREE"])

    def test_no_entry_pattern(self):
        data = make_data()
        # A bearish M15 candle in a bullish market is not an entry.
        data["M15"]["open"] = 1.1050
        data["M15"]["close"] = 1.1030
        data["M15"]["high"] = 1.1060

        self.assertEqual(evaluate(data)["reasons"], ["NO_ENTRY_PATTERN"])

    def test_weak_trend_rejected_when_filter_is_on(self):
        with patch.object(cfg, "MIN_TREND_GAP_ATR", 2.0):
            result = evaluate()

        self.assertEqual(result["reasons"], ["TREND_TOO_WEAK"])


# ==========================================
# DATA AND TIMING REASONS
# ==========================================

class TestDataAndTiming(unittest.TestCase):

    def test_missing_symbol_data(self):
        result = evaluate_trade("EURUSD", None, FakeBroker(), NOW)

        self.assertEqual(result["reasons"], ["DATA_UNAVAILABLE"])

    def test_missing_timeframe(self):
        data = make_data()
        data["H1"] = None

        self.assertEqual(evaluate(data)["reasons"], ["DATA_UNAVAILABLE"])

    def test_too_few_candles(self):
        data = make_data()
        data["M15"] = data["M15"].tail(50).reset_index(drop=True)

        self.assertEqual(evaluate(data)["reasons"], ["INSUFFICIENT_DATA"])

    def test_invalid_candle_prices(self):
        data = make_data()
        data["M15"].loc[10, "high"] = 0.5   # high below low

        self.assertEqual(evaluate(data)["reasons"], ["BAD_DATA"])

    def test_missing_latest_indicator(self):
        data = make_data()
        data["M15"].loc[ROWS - 1, "atr_14"] = float("nan")

        self.assertEqual(evaluate(data)["reasons"], ["BAD_DATA"])

    def test_early_nan_indicators_are_allowed(self):
        # Indicators legitimately start as NaN. Only the latest
        # candle needs valid values.
        data = make_data()

        for timeframe in data:
            data[timeframe].loc[0:49, "ema_20"] = float("nan")

        self.assertEqual(evaluate(data)["decision"], "BUY")

    def test_misaligned_timeframes(self):
        data = make_data()
        data["H4"]["time"] = data["H4"]["time"] + pd.Timedelta(hours=8)

        self.assertEqual(evaluate(data)["reasons"], ["MISALIGNED_DATA"])

    def test_market_closed_on_saturday(self):
        data = make_data(m15_close="2026-03-14 13:00")

        result = evaluate(data, now="2026-03-14 13:02")

        self.assertEqual(result["reasons"], ["MARKET_CLOSED"])

    def test_stale_data(self):
        result = evaluate(now="2026-03-10 16:30")

        self.assertEqual(result["reasons"], ["STALE_DATA"])

    def test_outside_trading_session(self):
        data = make_data(m15_close="2026-03-10 03:00")

        result = evaluate(data, now="2026-03-10 03:02")

        self.assertEqual(result["reasons"], ["OUTSIDE_SESSION"])

    def test_london_session_follows_daylight_saving(self):
        # 07:15 UTC in summer is 08:15 in London (session open).
        # 07:15 UTC in winter is 07:15 in London (session closed).
        summer = make_data(m15_close="2026-07-07 07:15")
        winter = make_data(m15_close="2026-01-13 07:15")

        with patch.object(cfg, "SESSIONS", {
            "London": cfg.SESSIONS["London"]
        }):
            summer_result = evaluate(summer, now="2026-07-07 07:17")
            winter_result = evaluate(winter, now="2026-01-13 07:17")

        self.assertEqual(summer_result["decision"], "BUY")
        self.assertEqual(winter_result["reasons"], ["OUTSIDE_SESSION"])


# ==========================================
# SPREAD FILTER (10% OF STOP-LOSS)
# ==========================================

class TestSpreadFilter(unittest.TestCase):

    def test_wide_spread_rejected(self):
        # Spread 0.0002 is about 22% of the 0.0009 stop.
        broker = FakeBroker(bid=1.10480, ask=1.10500)

        result = evaluate(broker=broker)

        self.assertEqual(result["reasons"], ["SPREAD_TOO_WIDE"])
        self.assertGreater(result["spread_to_stop"], 0.10)

    def test_spread_under_limit_allowed(self):
        # Spread 0.00008 is about 8.9% of the stop.
        broker = FakeBroker(bid=1.10492, ask=1.10500)

        self.assertEqual(evaluate(broker=broker)["decision"], "BUY")

    def test_limit_comes_from_config(self):
        broker = FakeBroker(bid=1.10492, ask=1.10500)

        with patch.object(cfg, "MAX_SPREAD_TO_STOP", 0.05):
            result = evaluate(broker=broker)

        self.assertEqual(result["reasons"], ["SPREAD_TOO_WIDE"])


# ==========================================
# PRICE SANITY CHECK
# ==========================================

class TestPriceSanity(unittest.TestCase):

    # The last M15 close is 1.1050 and the M15 ATR is 0.0006.

    def test_far_off_quote_rejected(self):
        # Both prices agree with each other (tiny spread) but sit
        # about 8 ATR above the last candle: a bad quote.
        broker = FakeBroker(bid=1.11000, ask=1.11002)

        result = evaluate(broker=broker)

        self.assertEqual(result["reasons"], ["PRICE_JUMP"])
        self.assertGreater(result["price_jump_atr"], 2.0)

    def test_normal_move_allowed(self):
        # About 0.8 ATR from the last close is an ordinary move.
        broker = FakeBroker(bid=1.10548, ask=1.10550)

        self.assertEqual(evaluate(broker=broker)["decision"], "BUY")

    def test_limit_comes_from_config(self):
        broker = FakeBroker(bid=1.10548, ask=1.10550)

        with patch.object(cfg, "MAX_PRICE_JUMP_ATR", 0.5):
            result = evaluate(broker=broker)

        self.assertEqual(result["reasons"], ["PRICE_JUMP"])

    def test_check_can_be_turned_off(self):
        broker = FakeBroker(bid=1.11000, ask=1.11002)

        with patch.object(cfg, "MAX_PRICE_JUMP_ATR", 0.0):
            result = evaluate(broker=broker)

        self.assertEqual(result["decision"], "BUY")

    def test_far_off_sell_quote_rejected(self):
        # Bearish setup with a quote far below the last close.
        broker = FakeBroker(bid=1.08000, ask=1.08002)

        result = evaluate(make_data(values=BEARISH), broker)

        self.assertEqual(result["reasons"], ["PRICE_JUMP"])


# ==========================================
# BROKER AND RISK REASONS
# ==========================================

class TestBrokerAndRisk(unittest.TestCase):

    def test_no_live_price(self):
        result = evaluate(broker=FakeBroker(no_tick=True))

        self.assertEqual(result["reasons"], ["DATA_UNAVAILABLE"])

    def test_stop_closer_than_broker_minimum(self):
        # 100 points x 0.00001 = 0.001, larger than the 0.0009 stop.
        result = evaluate(broker=FakeBroker(stops_level=100))

        self.assertEqual(result["reasons"], ["STOP_TOO_CLOSE"])

    def test_risk_limit_exceeded(self):
        error = ValueError(
            "Projected trade loss exceeds the permitted risk amount."
        )

        result = evaluate(broker=FakeBroker(size_error=error))

        self.assertEqual(result["reasons"], ["RISK_LIMIT"])

    def test_below_minimum_volume(self):
        error = ValueError("Position size is below the broker minimum.")

        result = evaluate(broker=FakeBroker(size_error=error))

        self.assertEqual(result["reasons"], ["BELOW_MIN_VOLUME"])

    def test_unknown_sizing_error(self):
        error = ValueError("Something unexpected.")

        result = evaluate(broker=FakeBroker(size_error=error))

        self.assertEqual(result["reasons"], ["SIZING_ERROR"])

    def test_insufficient_margin(self):
        # Needs 900, but only 50% of 1000 free margin is allowed.
        result = evaluate(broker=FakeBroker(margin=900.0, free=1000.0))

        self.assertEqual(result["reasons"], ["INSUFFICIENT_MARGIN"])


# ==========================================
# WATCHLIST
# ==========================================

class TestWatchlist(unittest.TestCase):

    def test_every_symbol_gets_a_result(self):
        processed = {
            "EURUSD": make_data(),
            "GBPUSD": None
        }

        results = evaluate_watchlist(processed, FakeBroker(), NOW)

        self.assertEqual(results["EURUSD"]["decision"], "BUY")
        self.assertEqual(results["GBPUSD"]["decision"], "NO TRADE")


if __name__ == "__main__":
    unittest.main()
# ==========================================
# FOREXAI: LIVE TRADE EVALUATION TEST
# ==========================================

# Runs the complete pipeline on LIVE MetaTrader 5 data:
#
#   MT5 data -> indicators -> evaluator -> BUY / SELL / NO TRADE
#
# This test is READ-ONLY. It never places trades.
#
# MT5 must be open and logged in to your demo account.
#
# Run it from the project root with:
#   python -m trading_engine.tests.test_live_trade_evaluation
#
# Most pairs will show NO TRADE most of the time. That is
# normal. The reason shown tells you which filter rejected it.

from collections import Counter

from config import strategy_config as cfg
from data.market_data import get_watchlist_market_data
from analysis.indicator_pipeline import process_market_data
from trading_engine.trade_evaluator import (
    MT5Broker,
    evaluate_watchlist,
    REASON_TEXT
)


# ==========================================
# HELPERS
# ==========================================

def pip_size(symbol_info):
    """
    One pip in price units.
    Brokers quote 5-digit (or 3-digit for JPY) prices, so a
    pip is 10 points. For 4-digit and 2-digit prices it is 1.
    """

    if symbol_info.digits in (3, 5):
        return symbol_info.point * 10

    return symbol_info.point


def print_spread_report(processed_data, broker):
    """
    Show the live spread for every pair compared with the
    stop-loss the strategy WOULD use right now.

    This shows how the 10% spread rule behaves for each pair
    even when there is no trade signal.
    """

    print("\n==========================================")
    print("LIVE SPREAD REPORT")
    print("==========================================")
    print(
        f"{'Pair':<8}{'Spread':>10}{'Stop':>10}"
        f"{'Spread/Stop':>14}   Status"
    )

    for symbol, symbol_data in processed_data.items():

        if not isinstance(symbol_data, dict):
            print(f"{symbol:<8}  (no data)")
            continue

        m15_data = symbol_data.get("M15")

        tick = broker.tick(symbol)
        info = broker.symbol_info(symbol)

        if m15_data is None or tick is None or info is None:
            print(f"{symbol:<8}  (price or data unavailable)")
            continue

        pip = pip_size(info)

        atr_value = float(m15_data.iloc[-1]["atr_14"])

        # The stop distance the strategy would use right now.
        stop_distance = atr_value * cfg.ATR_STOP_MULTIPLIER

        spread = tick.ask - tick.bid

        if stop_distance <= 0:
            print(f"{symbol:<8}  (ATR unavailable)")
            continue

        ratio = spread / stop_distance

        status = (
            "OK"
            if ratio <= cfg.MAX_SPREAD_TO_STOP + 1e-9
            else "TOO WIDE"
        )

        print(
            f"{symbol:<8}"
            f"{spread / pip:>10.1f}"
            f"{stop_distance / pip:>10.1f}"
            f"{ratio:>13.1%}   {status}"
        )

    print("\nSpread and Stop are shown in pips.")


def check_result(symbol, result):
    """
    Confirm one evaluation result is internally consistent.
    Raises an error if the evaluator returned something broken.
    """

    decision = result.get("decision")

    if decision not in ("BUY", "SELL", "NO TRADE"):
        raise AssertionError(f"{symbol}: invalid decision {decision!r}.")

    # Every NO TRADE must explain itself with a known reason.
    if decision == "NO TRADE":

        reasons = result.get("reasons")

        if not reasons:
            raise AssertionError(f"{symbol}: NO TRADE without a reason.")

        for reason in reasons:
            if reason not in REASON_TEXT:
                raise AssertionError(
                    f"{symbol}: unknown reason code {reason!r}."
                )

        return

    # A BUY or SELL must have a sensible plan and position size.
    plan = result["plan"]
    sizing = result["sizing"]

    if decision == "BUY":
        if not plan["stop_loss"] < plan["entry_price"] < plan["take_profit"]:
            raise AssertionError(f"{symbol}: BUY levels are out of order.")

    if decision == "SELL":
        if not plan["take_profit"] < plan["entry_price"] < plan["stop_loss"]:
            raise AssertionError(f"{symbol}: SELL levels are out of order.")

    if plan["spread_to_stop"] > cfg.MAX_SPREAD_TO_STOP + 1e-9:
        raise AssertionError(f"{symbol}: approved with too wide a spread.")

    if sizing["position_size"] <= 0:
        raise AssertionError(f"{symbol}: position size must be positive.")

    if sizing["projected_trade_loss"] > sizing["risk_amount"] + 1e-9:
        raise AssertionError(f"{symbol}: projected loss exceeds risk amount.")


def print_result(symbol, result):
    """Print one pair's evaluation in plain language."""

    print(f"\n=== {symbol} ===")
    print(f"Decision: {result['decision']}")

    if "h4_trend" in result:
        print(f"H4 trend: {result['h4_trend']}")
        print(f"H1 confirmation: {result['h1_trend']}")

    if result["decision"] == "NO TRADE":
        print(f"Reason: {result['reasons'][0]}")
        print(f"Detail: {result['message']}")
        return

    plan = result["plan"]
    sizing = result["sizing"]

    print(f"Entry price: {plan['entry_price']}")
    print(f"Stop-loss: {plan['stop_loss']}")
    print(f"Take-profit: {plan['take_profit']}")
    print(f"Planned reward per 1 risk: {plan['planned_risk_reward']:.2f}")
    print(f"Real reward per 1 risk after spread: {plan['net_risk_reward']:.2f}")
    print(f"Spread as share of stop-loss: {plan['spread_to_stop']:.1%}")
    print(f"Position size (lots): {sizing['position_size']}")
    print(f"Money at risk: {sizing['risk_amount']:.2f}")
    print(f"Projected loss at stop-loss: {sizing['projected_trade_loss']:.2f}")
    print("Waiting for your approval. No order has been placed.")


# ==========================================
# LIVE TRADE EVALUATION TEST
# ==========================================

def test_live_trade_evaluation():

    print("\nStarting ForexAI live trade evaluation test...")
    print("This test is read-only. It never places trades.")

    # --------------------------------------
    # STEP 1: Retrieve MT5 market data
    # --------------------------------------

    print(f"\nRetrieving {cfg.CANDLES_TO_FETCH} candles per timeframe...")

    market_data = get_watchlist_market_data(
        number_of_candles=cfg.CANDLES_TO_FETCH
    )

    if market_data is None:
        raise RuntimeError(
            "Market data retrieval failed. "
            "Check that MT5 is open and connected."
        )

    # --------------------------------------
    # STEP 2: Calculate technical indicators
    # --------------------------------------

    print("\nProcessing technical indicators...")

    processed_data = process_market_data(market_data)

    if processed_data is None:
        raise RuntimeError(
            "The indicator pipeline returned no processed data."
        )

    # --------------------------------------
    # STEP 3: Evaluate every pair
    # --------------------------------------

    print("\nEvaluating all currency pairs...")

    # One MT5 connection stays open for the whole evaluation.
    with MT5Broker() as broker:

        results = evaluate_watchlist(processed_data, broker)

        for symbol, result in results.items():
            check_result(symbol, result)
            print_result(symbol, result)

        print_spread_report(processed_data, broker)

    # --------------------------------------
    # STEP 4: Summary
    # --------------------------------------

    decisions = Counter(
        result["decision"] for result in results.values()
    )

    reasons = Counter(
        result["reasons"][0]
        for result in results.values()
        if result["decision"] == "NO TRADE"
    )

    print("\n==========================================")
    print("LIVE TRADE EVALUATION SUMMARY")
    print("==========================================")

    print(f"Pairs evaluated: {len(results)}")
    print(f"BUY: {decisions['BUY']}")
    print(f"SELL: {decisions['SELL']}")
    print(f"NO TRADE: {decisions['NO TRADE']}")

    if reasons:
        print("\nNO TRADE reasons:")

        for reason, count in reasons.most_common():
            print(f"  {reason}: {count}")

    if reasons.get("MARKET_CLOSED"):
        print(
            "\nThe forex market is closed right now, so every pair "
            "is rejected. Run this test again during trading hours."
        )

    print("\nLIVE TRADE EVALUATION TEST COMPLETED.")


if __name__ == "__main__":

    try:
        test_live_trade_evaluation()

    except Exception as error:

        print("\nLIVE TRADE EVALUATION TEST FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise

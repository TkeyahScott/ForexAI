# ==========================================
# FOREXAI: LIVE WHAT-IF SIZING TEST
# ==========================================

# Checks the parts of the evaluator that only run AFTER a
# BUY or SELL signal: position sizing and margin.
#
# For each pair it builds a PRETEND BUY and a PRETEND SELL
# from the current live price, then runs them through the real
# MT5 sizing and margin code.
#
# This test is READ-ONLY. It never places trades.
#
# MT5 must be open and logged in to your demo account.
#
# Run it from the project root with:
#   python -m trading_engine.tests.test_live_whatif_sizing
#
# To test other pairs:
#   python -m trading_engine.tests.test_live_whatif_sizing EURUSD GBPJPY

import sys

from config import strategy_config as cfg
from trading_engine.trade_evaluator import (
    MT5Broker,
    _round_conservative
)


# ==========================================
# SETTINGS
# ==========================================

# Pairs tested by default. USDJPY checks that a JPY pair
# is converted into your account currency correctly.
DEFAULT_SYMBOLS = ["EURUSD", "USDJPY", "USDCHF"]

# Pretend stop-loss distance in pips. A fixed distance keeps
# this test independent of the current market data.
STOP_PIPS = 10

# Keys the evaluator expects from the sizing result.
REQUIRED_SIZING_KEYS = [
    "position_size",
    "risk_amount",
    "projected_trade_loss"
]


# ==========================================
# HELPERS
# ==========================================

def pip_size(symbol_info):
    """One pip in price units (10 points on 5- and 3-digit prices)."""

    if symbol_info.digits in (3, 5):
        return symbol_info.point * 10

    return symbol_info.point


def read_account():
    """Account balance, currency and leverage from MT5."""

    import MetaTrader5 as mt5

    account = mt5.account_info()

    if account is None:
        raise RuntimeError("Could not read the MT5 account.")

    return account.balance, account.currency, account.leverage


def manual_loss_estimate(symbol_info, stop_distance, volume):
    """
    Independent loss estimate from the symbol's tick values.
    Used to cross-check the number MT5 calculated.
    Returns None if the symbol does not provide the values.
    """

    tick_size = getattr(symbol_info, "trade_tick_size", 0)
    tick_value = getattr(symbol_info, "trade_tick_value_loss", 0)

    if not tick_size or not tick_value:
        return None

    return (stop_distance / tick_size) * tick_value * volume


def run_one_case(broker, symbol, direction, balance, tick=None):
    """
    Run one pretend trade through sizing and margin.

    Returns a dict describing the outcome.
    """

    # BUY and SELL share one quote so they reflect the same moment.
    if tick is None:
        tick = broker.tick(symbol)

    info = broker.symbol_info(symbol)

    if tick is None or info is None:
        raise RuntimeError(f"No live price or symbol info for {symbol}.")

    pip = pip_size(info)
    digits = int(info.digits)

    # BUY enters at the ask. SELL enters at the bid.
    entry = round(tick.ask if direction == "BUY" else tick.bid, digits)

    # Pretend stop and target, using the strategy's reward ratio.
    stop_distance = STOP_PIPS * pip

    if direction == "BUY":
        stop_raw = entry - stop_distance
        target_raw = entry + stop_distance * cfg.RISK_REWARD_RATIO
    else:
        stop_raw = entry + stop_distance
        target_raw = entry - stop_distance * cfg.RISK_REWARD_RATIO

    stop_loss = _round_conservative(stop_raw, digits, direction)
    take_profit = _round_conservative(target_raw, digits, direction)

    outcome = {
        "symbol": symbol,
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "bid": tick.bid,
        "ask": tick.ask,
        "spread_pips": (tick.ask - tick.bid) / pip,
        "status": "OK",
        "warnings": []
    }

    # The evaluator would reject this quote on its spread rule.
    if (tick.ask - tick.bid) / stop_distance > cfg.MAX_SPREAD_TO_STOP + 1e-9:
        outcome["warnings"].append(
            f"Spread is {outcome['spread_pips']:.1f} pips, more than "
            f"{cfg.MAX_SPREAD_TO_STOP:.0%} of the {STOP_PIPS}-pip stop. "
            f"The evaluator would reject this quote."
        )

    # --------------------------------------
    # Position size through MT5
    # --------------------------------------

    try:
        sizing = broker.position_size(
            symbol, direction, entry, stop_loss, cfg.RISK_PERCENTAGE
        )

    except (ValueError, RuntimeError) as error:
        # A refusal is a valid outcome. For example, a small
        # account may not afford the broker's minimum lot.
        outcome["status"] = "REJECTED"
        outcome["detail"] = str(error)
        return outcome

    missing = [
        key for key in REQUIRED_SIZING_KEYS if key not in sizing
    ]

    if missing:
        raise AssertionError(
            f"{symbol} {direction}: sizing result is missing "
            f"{missing}. Keys returned: {sorted(sizing.keys())}"
        )

    volume = sizing["position_size"]
    risk_amount = sizing["risk_amount"]
    projected_loss = sizing["projected_trade_loss"]

    outcome["volume"] = volume
    outcome["risk_amount"] = risk_amount
    outcome["projected_loss"] = projected_loss

    # --------------------------------------
    # Consistency checks
    # --------------------------------------

    if volume <= 0:
        raise AssertionError(f"{symbol} {direction}: volume must be positive.")

    if projected_loss > risk_amount + 1e-9:
        raise AssertionError(
            f"{symbol} {direction}: projected loss {projected_loss:.2f} "
            f"exceeds the risk amount {risk_amount:.2f}."
        )

    # The risk amount should be about balance x risk percentage.
    expected_risk = balance * cfg.RISK_PERCENTAGE / 100

    if abs(risk_amount - expected_risk) > expected_risk * 0.01:
        outcome["warnings"].append(
            f"Risk amount {risk_amount:.2f} differs from "
            f"{cfg.RISK_PERCENTAGE}% of balance ({expected_risk:.2f})."
        )

    # The loss should be close to the risk amount, but never above it.
    # A large gap means the lot size was rounded down a lot.
    if projected_loss < risk_amount * 0.5:
        outcome["warnings"].append(
            "Projected loss is under half the risk amount. "
            "The broker's lot step may be coarse for this stop size."
        )

    # Cross-check against an independent tick-value calculation.
    estimate = manual_loss_estimate(info, abs(entry - stop_loss), volume)

    if estimate is not None and projected_loss > 0:

        difference = abs(estimate - projected_loss) / projected_loss

        outcome["manual_loss"] = estimate

        if difference > 0.02:
            outcome["warnings"].append(
                f"MT5 loss {projected_loss:.2f} and tick-value estimate "
                f"{estimate:.2f} differ by {difference:.1%}."
            )

    # --------------------------------------
    # Margin
    # --------------------------------------

    margin_needed = broker.margin_required(
        symbol, direction, volume, entry
    )

    free_margin = broker.free_margin()

    if margin_needed is None or free_margin is None:
        raise AssertionError(
            f"{symbol} {direction}: could not read margin information."
        )

    outcome["margin_needed"] = margin_needed
    outcome["free_margin"] = free_margin

    if margin_needed > free_margin * cfg.MAX_MARGIN_USAGE:
        outcome["status"] = "MARGIN TOO HIGH"

    return outcome


def print_case(outcome):
    """Print one pretend trade in plain language."""

    print(f"\n--- {outcome['symbol']} pretend {outcome['direction']} ---")
    print(
        f"Quote: bid {outcome['bid']} / ask {outcome['ask']} "
        f"(spread {outcome['spread_pips']:.1f} pips)"
    )
    print(f"Entry: {outcome['entry']}")
    print(f"Stop-loss: {outcome['stop_loss']}  ({STOP_PIPS} pips)")
    print(f"Take-profit: {outcome['take_profit']}")

    if outcome["status"] == "REJECTED":
        print(f"Sizing refused: {outcome['detail']}")
        return

    print(f"Position size (lots): {outcome['volume']}")
    print(f"Money at risk (limit): {outcome['risk_amount']:.2f}")
    print(f"Projected loss at stop-loss: {outcome['projected_loss']:.2f}")

    if "manual_loss" in outcome:
        print(f"Tick-value cross-check: {outcome['manual_loss']:.2f}")

    print(f"Margin needed: {outcome['margin_needed']:.2f}")
    print(f"Free margin: {outcome['free_margin']:.2f}")
    print(f"Margin result: {outcome['status']}")

    for warning in outcome["warnings"]:
        print(f"WARNING: {warning}")


# ==========================================
# LIVE WHAT-IF SIZING TEST
# ==========================================

def test_live_whatif_sizing(symbols=None):

    symbols = symbols or DEFAULT_SYMBOLS

    print("\nStarting ForexAI live what-if sizing test...")
    print("This test is read-only. It never places trades.")

    outcomes = []

    # One MT5 connection stays open for the whole test.
    with MT5Broker() as broker:

        balance, currency, leverage = read_account()

        print(f"\nAccount balance: {balance:.2f} {currency}")
        print(f"Leverage: 1:{leverage}")
        print(f"Risk per trade: {cfg.RISK_PERCENTAGE}%")
        print(f"Pretend stop-loss: {STOP_PIPS} pips")

        for symbol in symbols:

            # One quote per pair, used for both directions.
            tick = broker.tick(symbol)

            for direction in ("BUY", "SELL"):

                outcome = run_one_case(
                    broker, symbol, direction, balance, tick
                )

                outcomes.append(outcome)
                print_case(outcome)

    # --------------------------------------
    # Summary
    # --------------------------------------

    sized = [o for o in outcomes if o["status"] != "REJECTED"]
    rejected = [o for o in outcomes if o["status"] == "REJECTED"]
    warned = [o for o in outcomes if o["warnings"]]
    margin_high = [o for o in outcomes if o["status"] == "MARGIN TOO HIGH"]

    print("\n==========================================")
    print("LIVE WHAT-IF SIZING SUMMARY")
    print("==========================================")
    print(f"Pretend trades run: {len(outcomes)}")
    print(f"Sized successfully: {len(sized)}")
    print(f"Refused by sizing: {len(rejected)}")
    print(f"Margin too high: {len(margin_high)}")
    print(f"With warnings: {len(warned)}")

    if not sized:
        print(
            "\nEvery pretend trade was refused. Check the messages "
            "above, for example a minimum lot size that is too large "
            "for this account at 1% risk."
        )
    elif not warned and not margin_high:
        print("\nSizing and margin work and the numbers agree.")

    print("\nLIVE WHAT-IF SIZING TEST COMPLETED.")


if __name__ == "__main__":

    try:
        test_live_whatif_sizing(sys.argv[1:])

    except Exception as error:

        print("\nLIVE WHAT-IF SIZING TEST FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
# ==========================================
# FOREXAI: TRADE CHECK
# ==========================================

# You choose the pair and the direction. ForexAI checks the trade
# and answers GO or NO-GO, with the reason for every check.
#
# ForexAI never places the trade. The decision stays with you.
#
# The checks, in order:
#
#   Market data      Data is complete, fresh and lined up.
#   Trading session  London or New York is open (a warning only).
#   Trend            H4 and H1 back the direction (a warning only).
#   Live price       A live price and trade levels can be built.
#   Price sanity     The live price is close to the last candle.
#   Spread           The spread is small next to the stop-loss.
#   Broker minimum   Stop and target are far enough from the price.
#   Position size    The lot size fits the risk limit.
#   Margin           The account has enough free margin.
#   Account state    Balance, open trades and today's loss are known.
#   Open trades      Not too many trades are already open.
#   Currency risk    Not too many trades lean the same way.
#   Total risk       Money at risk across all trades is within limits.
#   Daily loss       Today's loss limit would not be broken.
#
# A FAIL on any check means NO-GO. A WARN is shown but does not block.
#
# Run it with MetaTrader 5 open and logged in:
#   python -m dashboard.trade_check EURUSD BUY
#
# This script is READ-ONLY. It never places trades.

import sys

import pandas as pd

from analysis.trade_analyzer import analyze_h4_trend, confirm_h1_trend
from config import strategy_config as cfg
from risk_management.portfolio_rules import check_portfolio_limits
from trading_engine.trade_evaluator import (
    _as_utc,
    _candle_close,
    _in_session,
    check_data_and_timing,
    evaluate_entry
)


PASS = "PASS"
FAIL = "FAIL"
WARN = "WARN"
SKIPPED = "SKIPPED"


# The entry checks in the order the evaluator runs them, with the
# reason codes that belong to each.
ENTRY_GATES = [
    ("Live price", ("DATA_UNAVAILABLE", "BAD_DATA")),
    ("Price sanity", ("PRICE_JUMP",)),
    ("Spread", ("SPREAD_TOO_WIDE",)),
    ("Broker minimum", ("STOP_TOO_CLOSE",)),
    ("Position size", ("RISK_LIMIT", "BELOW_MIN_VOLUME", "SIZING_ERROR")),
    ("Margin", ("INSUFFICIENT_MARGIN",))
]

PORTFOLIO_GATES = {
    "MAX_OPEN_TRADES": "Open trades",
    "CURRENCY_EXPOSURE": "Currency risk",
    "TOTAL_RISK": "Total risk",
    "DAILY_LOSS": "Daily loss"
}

ALL_GATES = (
    ["Market data", "Trading session", "Trend"]
    + [name for name, _ in ENTRY_GATES]
    + ["Account state"]
    + list(PORTFOLIO_GATES.values())
)


# ==========================================
# SMALL HELPERS
# ==========================================

def _gate(name, status, message):
    return {"name": name, "status": status, "message": message}


def open_sessions(close_time):
    """Names of the sessions that are open at this moment."""

    names = []

    for name, (zone, start, end) in cfg.SESSIONS.items():

        if start <= close_time.tz_convert(zone).time() < end:
            names.append(name)

    return names


def failing_entry_gate(entry):
    """
    Which entry check a rejected result belongs to.

    Data errors can come from several places, so the stage the
    evaluator reached tells them apart.
    """

    reason = entry["reasons"][0]

    if reason in ("DATA_UNAVAILABLE", "BAD_DATA"):

        if entry.get("sizing") is not None:
            return "Margin"

        if entry.get("plan") is not None:
            return "Position size"

        return "Live price"

    for name, reasons in ENTRY_GATES:
        if reason in reasons:
            return name

    return "Live price"


def entry_pass_messages(entry):
    """What to say about each entry check when it passed."""

    plan = entry["plan"]
    sizing = entry["sizing"]

    return {
        "Live price": (
            f"Entry {plan['entry_price']}, stop-loss {plan['stop_loss']}, "
            f"take-profit {plan['take_profit']}."
        ),
        "Price sanity": "The live price is close to the last candle.",
        "Spread": (
            f"The spread is {plan['spread_to_stop']:.1%} of the stop-loss "
            f"(limit {cfg.MAX_SPREAD_TO_STOP:.0%})."
        ),
        "Broker minimum": "Stop and target are far enough from the price.",
        "Position size": (
            f"{sizing['position_size']} lots, risking "
            f"{sizing['projected_trade_loss']:.2f}."
        ),
        "Margin": "There is enough free margin."
    }


# ==========================================
# THE CHECK
# ==========================================

def check_trade(symbol, direction, symbol_data, broker, now=None):
    """
    Check one trade you are thinking of taking.

    Args:
        symbol: The broker's symbol name, e.g. "EURUSD".
        direction: "BUY" or "SELL".
        symbol_data: Dict with processed "H4", "H1" and "M15" frames.
        broker: Provides live prices and account details
            (MT5Broker, or a stand-in in tests).
        now: Current UTC time. Defaults to the real clock.

    Returns:
        dict with verdict ("GO" or "NO-GO"), gates (every check in
        order with PASS, FAIL, WARN or SKIPPED and a message), plan,
        sizing, trend, account and reasons.
    """

    direction = str(direction).upper()

    if direction not in ("BUY", "SELL"):
        raise ValueError("Direction must be BUY or SELL.")

    now = pd.Timestamp.now(tz="UTC") if now is None else _as_utc(now)

    gates = {}

    result = {
        "symbol": symbol,
        "direction": direction,
        "verdict": "NO-GO",
        "gates": [],
        "plan": None,
        "sizing": None,
        "trend": None,
        "account": None,
        "reasons": []
    }

    def finish():
        """Order the gates, mark unchecked ones and decide."""

        for name in ALL_GATES:
            gates.setdefault(name, _gate(name, SKIPPED, "Not checked."))

        result["gates"] = [gates[name] for name in ALL_GATES]

        result["verdict"] = (
            "NO-GO"
            if any(g["status"] == FAIL for g in result["gates"])
            else "GO"
        )

        return result

    # --------------------------------------
    # Market data (blocks everything if bad)
    # --------------------------------------

    problem = check_data_and_timing(
        symbol, symbol_data, now, check_session=False
    )

    if problem:
        gates["Market data"] = _gate("Market data", FAIL, problem["message"])
        result["reasons"] = list(problem["reasons"])
        return finish()

    gates["Market data"] = _gate(
        "Market data", PASS, "Data is complete, fresh and lined up."
    )

    # --------------------------------------
    # Session (a warning, not a block)
    # --------------------------------------

    close_time = _candle_close(symbol_data["M15"], "M15")

    sessions = open_sessions(close_time)

    if sessions:
        gates["Trading session"] = _gate(
            "Trading session", PASS, f"{' and '.join(sessions)} open."
        )
    else:
        gates["Trading session"] = _gate(
            "Trading session", WARN,
            "Neither London nor New York is open. Spreads and moves "
            "can be erratic."
        )

    # --------------------------------------
    # Trend (a warning, not a block)
    # --------------------------------------

    h4_trend = analyze_h4_trend(symbol_data["H4"])
    h1_trend = confirm_h1_trend(symbol_data["H1"])

    result["trend"] = {"h4_trend": h4_trend, "h1_trend": h1_trend}

    wanted = "BULLISH" if direction == "BUY" else "BEARISH"
    opposite = "BEARISH" if direction == "BUY" else "BULLISH"

    if h4_trend == wanted and h1_trend == wanted:
        gates["Trend"] = _gate(
            "Trend", PASS,
            f"H4 and H1 are both {wanted.lower()}, the same way as "
            f"this {direction}."
        )
    elif h4_trend == opposite and h1_trend == opposite:
        gates["Trend"] = _gate(
            "Trend", WARN,
            f"H4 and H1 are both {opposite.lower()}. This {direction} "
            f"goes against the trend."
        )
    else:
        gates["Trend"] = _gate(
            "Trend", WARN,
            f"H4 is {h4_trend.lower()} and H1 is {h1_trend.lower()}. "
            f"The trend does not clearly back this {direction}."
        )

    # --------------------------------------
    # The entry: price, levels, spread, size, margin
    # --------------------------------------

    entry = evaluate_entry(
        symbol, direction, symbol_data, broker, result["trend"]
    )

    result["plan"] = entry.get("plan")
    result["sizing"] = entry.get("sizing")

    if entry["decision"] in ("BUY", "SELL"):

        messages = entry_pass_messages(entry)

        for name, _ in ENTRY_GATES:
            gates[name] = _gate(name, PASS, messages[name])

    else:

        failed = failing_entry_gate(entry)

        result["reasons"].append(entry["reasons"][0])

        reached = True

        for name, _ in ENTRY_GATES:

            if name == failed:
                gates[name] = _gate(name, FAIL, entry["message"])
                reached = False

            elif reached:
                gates[name] = _gate(name, PASS, "OK.")

    # --------------------------------------
    # Account state
    # --------------------------------------

    try:

        balance = broker.account_balance()
        open_positions = broker.open_positions()
        daily_loss = broker.daily_loss(now)

        if balance is None or not balance > 0:
            raise RuntimeError("Could not read the account balance.")

    except Exception as error:

        gates["Account state"] = _gate(
            "Account state", FAIL, f"Could not read the account: {error}"
        )

        return finish()

    result["account"] = {
        "balance": balance,
        "open_trades": len(open_positions),
        "daily_loss": daily_loss
    }

    unprotected = [p for p in open_positions if p.get("assumed_risk")]

    summary = (
        f"Balance {balance:.2f}, {len(open_positions)} open trade(s), "
        f"lost {daily_loss:.2f} today."
    )

    if unprotected:
        gates["Account state"] = _gate(
            "Account state", WARN,
            f"{summary} {len(unprotected)} open trade(s) have no "
            f"stop-loss, so a normal risk was assumed for them."
        )
    else:
        gates["Account state"] = _gate("Account state", PASS, summary)

    # --------------------------------------
    # Account-wide limits (need the trade's risk)
    # --------------------------------------

    if entry.get("sizing") is not None:

        limits = check_portfolio_limits(
            {
                "symbol": symbol,
                "direction": direction,
                "risk_money": entry["sizing"]["projected_trade_loss"]
            },
            open_positions,
            balance,
            daily_loss
        )

        for check in limits["checks"]:

            name = PORTFOLIO_GATES[check["code"]]

            gates[name] = _gate(
                name,
                PASS if check["passed"] else FAIL,
                check["message"]
            )

        result["reasons"].extend(limits["reasons"])

    return finish()


# ==========================================
# THE REPORT
# ==========================================

def format_report(result):
    """The result as plain text."""

    lines = [
        "",
        "==========================================",
        f"TRADE CHECK: {result['direction']} {result['symbol']}",
        "==========================================",
        f"Verdict: {result['verdict']}",
        "",
        "Checks:"
    ]

    for gate in result["gates"]:

        lines.append(
            f"  {gate['status']:<8}{gate['name']:<18}{gate['message']}"
        )

    plan = result["plan"]
    sizing = result["sizing"]

    if plan and sizing:

        lines += [
            "",
            "Trade plan:",
            f"  Entry:           {plan['entry_price']}",
            f"  Stop-loss:       {plan['stop_loss']}",
            f"  Take-profit:     {plan['take_profit']}",
            f"  Lots:            {sizing['position_size']}",
            f"  Money at risk:   {sizing['projected_trade_loss']:.2f}",
            f"  Reward per 1 risk after the spread: "
            f"{plan['net_risk_reward']:.2f}"
        ]

    lines.append("")

    if result["verdict"] == "GO":

        warnings = [g for g in result["gates"] if g["status"] == WARN]

        if warnings:
            lines.append(
                f"Every blocking check passed, with {len(warnings)} "
                f"warning(s) above."
            )
        else:
            lines.append("Every check passed.")

        lines.append(
            "This is a check only. No order has been placed. "
            "The decision is yours."
        )

    else:

        first = next(g for g in result["gates"] if g["status"] == FAIL)

        lines.append(
            f"Do not take this trade as it stands. First problem: "
            f"{first['name']}. {first['message']}"
        )

    lines.append("")

    return "\n".join(lines)


# ==========================================
# RUN LIVE
# ==========================================

def run_live(symbol, direction):
    """Fetch live data and check one trade."""

    import MetaTrader5 as mt5

    from analysis.indicator_pipeline import process_market_data
    from data.market_data import get_historical_data
    from trading_engine.trade_evaluator import MT5Broker

    timeframes = {
        "M15": mt5.TIMEFRAME_M15,
        "H1": mt5.TIMEFRAME_H1,
        "H4": mt5.TIMEFRAME_H4
    }

    # Each call opens and closes its own MT5 connection, so the data
    # is gathered first and the broker connection comes afterwards.
    raw = {
        name: get_historical_data(symbol, value, cfg.CANDLES_TO_FETCH)
        for name, value in timeframes.items()
    }

    if any(frame is None for frame in raw.values()):
        raise RuntimeError(
            f"Could not retrieve market data for {symbol}. "
            f"Check the symbol name and that MT5 is connected."
        )

    symbol_data = process_market_data({symbol: raw})[symbol]

    with MT5Broker() as broker:
        result = check_trade(symbol, direction, symbol_data, broker)

    print(format_report(result))

    return result


if __name__ == "__main__":

    if len(sys.argv) != 3:
        raise SystemExit(
            "Usage: python -m dashboard.trade_check SYMBOL BUY|SELL"
        )

    try:
        run_live(sys.argv[1], sys.argv[2])

    except Exception as error:

        print("\nTRADE CHECK FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
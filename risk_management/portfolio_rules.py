# ==========================================
# FOREXAI: PORTFOLIO RULES
# ==========================================

# Checks a proposed trade against limits on the WHOLE account:
#
#   1. How many trades are already open.
#   2. How many trades already lean the same way on a currency.
#   3. How much money is at risk across all trades.
#   4. How much has already been lost today.
#
# This module is READ-ONLY and does not place trades. It works on
# plain numbers, so it can be tested without MetaTrader 5. The
# limits themselves live in config/risk_config.py.
#
# Open positions and the new trade are plain dictionaries:
#
#   {"symbol": "EURUSD", "direction": "BUY", "risk_money": 30.0}
#
# risk_money is the money lost if the trade reaches its stop-loss.

from collections import Counter

from config import risk_config as rcfg


DIRECTIONS = ("BUY", "SELL")


# ==========================================
# CURRENCY EXPOSURE
# ==========================================

def split_currencies(symbol):
    """
    Split a pair into its base and quote currency.

    "EURUSD" gives ("EUR", "USD"). Broker suffixes such as
    "EURUSD.m" are ignored.
    """

    letters = "".join(
        character for character in str(symbol).upper()
        if character.isalpha()
    )

    if len(letters) < 6:
        raise ValueError(f"Cannot read the currencies in '{symbol}'.")

    return letters[:3], letters[3:6]


def currency_sides(symbol, direction):
    """
    Which way a trade leans on each of its two currencies.

    BUY EURUSD is long EUR and short USD.
    SELL EURUSD is short EUR and long USD.

    Returns:
        list of (currency, "long" or "short").
    """

    if direction not in DIRECTIONS:
        raise ValueError("Direction must be BUY or SELL.")

    base, quote = split_currencies(symbol)

    if direction == "BUY":
        return [(base, "long"), (quote, "short")]

    return [(base, "short"), (quote, "long")]


def exposure_counts(positions):
    """
    Count open trades leaning each way on each currency.

    Returns:
        Counter keyed by (currency, side), for example
        {("USD", "short"): 2, ("EUR", "long"): 1}.
    """

    counts = Counter()

    for position in positions:
        for side in currency_sides(
            position["symbol"], position["direction"]
        ):
            counts[side] += 1

    return counts


# ==========================================
# VALIDATION
# ==========================================

def _check_trade(trade, label):
    """Make sure a trade dictionary is usable."""

    for key in ("symbol", "direction", "risk_money"):
        if key not in trade:
            raise ValueError(f"{label} is missing '{key}'.")

    if trade["direction"] not in DIRECTIONS:
        raise ValueError(f"{label} direction must be BUY or SELL.")

    risk = trade["risk_money"]

    if not isinstance(risk, (int, float)) or isinstance(risk, bool):
        raise ValueError(f"{label} risk_money must be a number.")

    if risk != risk or risk < 0 or risk == float("inf"):
        raise ValueError(f"{label} risk_money must be zero or more.")

    # Fails clearly if the symbol cannot be read.
    split_currencies(trade["symbol"])


# ==========================================
# THE FOUR CHECKS
# ==========================================

def check_portfolio_limits(new_trade, open_positions, balance, daily_loss):
    """
    Check a proposed trade against the account-level limits.

    Args:
        new_trade: The trade being considered.
        open_positions: List of trades that are already open.
        balance: Account balance used to turn percentages into money.
        daily_loss: Money lost so far today, as a positive number
            (0 if today is break-even or profitable).

    Returns:
        dict with:
            allowed: True only if every check passed.
            checks: all four checks, each with a code, whether it
                passed and a plain-language message.
            reasons: the codes of the checks that failed.
    """

    _check_trade(new_trade, "The new trade")

    for position in open_positions:
        _check_trade(position, "An open position")

    if not isinstance(balance, (int, float)) or not balance > 0:
        raise ValueError("Balance must be greater than zero.")

    if not isinstance(daily_loss, (int, float)) or daily_loss < 0:
        raise ValueError("Daily loss must be zero or more.")

    checks = []

    # The tiny extra amount absorbs floating-point noise when a total
    # lands exactly on a limit.
    tolerance = 1e-9

    # --------------------------------------
    # 1. Number of open trades
    # --------------------------------------

    open_count = len(open_positions)

    checks.append({
        "code": "MAX_OPEN_TRADES",
        "passed": open_count < rcfg.MAX_OPEN_TRADES,
        "message": (
            f"{open_count} of {rcfg.MAX_OPEN_TRADES} allowed trades "
            f"are open."
        )
    })

    # --------------------------------------
    # 2. Currency exposure
    # --------------------------------------

    counts = exposure_counts(open_positions)

    crowded = []

    for currency, side in currency_sides(
        new_trade["symbol"], new_trade["direction"]
    ):

        existing = counts[(currency, side)]

        if existing >= rcfg.MAX_TRADES_PER_CURRENCY_SIDE:
            crowded.append(
                f"{existing} open trades are already {side} {currency}"
            )

    checks.append({
        "code": "CURRENCY_EXPOSURE",
        "passed": not crowded,
        "message": (
            "; ".join(crowded) + f" (limit {rcfg.MAX_TRADES_PER_CURRENCY_SIDE})."
            if crowded
            else "No currency would be over-concentrated."
        )
    })

    # --------------------------------------
    # 3. Total money at risk
    # --------------------------------------

    open_risk = sum(position["risk_money"] for position in open_positions)

    total_risk = open_risk + new_trade["risk_money"]

    risk_limit = balance * rcfg.MAX_TOTAL_RISK_PERCENT / 100

    checks.append({
        "code": "TOTAL_RISK",
        "passed": total_risk <= risk_limit + tolerance,
        "message": (
            f"Total risk with this trade would be {total_risk:.2f} "
            f"({total_risk / balance:.1%} of the balance). "
            f"The limit is {risk_limit:.2f} "
            f"({rcfg.MAX_TOTAL_RISK_PERCENT}%)."
        )
    })

    # --------------------------------------
    # 4. Daily loss limit
    # --------------------------------------

    loss_limit = balance * rcfg.MAX_DAILY_LOSS_PERCENT / 100

    remaining = loss_limit - daily_loss

    checks.append({
        "code": "DAILY_LOSS",
        "passed": new_trade["risk_money"] <= remaining + tolerance,
        "message": (
            f"Lost {daily_loss:.2f} today. Room left before the "
            f"{rcfg.MAX_DAILY_LOSS_PERCENT}% daily limit "
            f"({loss_limit:.2f}): {max(remaining, 0):.2f}. "
            f"This trade risks {new_trade['risk_money']:.2f}."
        )
    })

    reasons = [check["code"] for check in checks if not check["passed"]]

    return {
        "allowed": not reasons,
        "checks": checks,
        "reasons": reasons
    }
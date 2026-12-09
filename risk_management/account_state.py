# ==========================================
# FOREXAI: ACCOUNT STATE
# ==========================================

# The arithmetic behind "how much have I lost today?".
#
# These functions work on plain numbers and lists, so they can be
# tested without MetaTrader 5. The live broker (MT5Broker) fetches
# the raw deals and positions and passes them in.
#
# This module is READ-ONLY and does not place trades.

from datetime import timedelta

import pandas as pd

from config import strategy_config as cfg


# Deal types that are real trades. MT5 also records deposits,
# withdrawals and credits as deals, and those must not count.
TRADE_DEAL_TYPES = (0, 1)   # 0 = buy, 1 = sell


def forex_day_start(now):
    """
    When the current forex trading day began.

    The forex day rolls over at 17:00 New York time, which is
    midnight on your broker's clock.

    Returns:
        A UTC timestamp.
    """

    moment = pd.Timestamp(now)

    if moment.tzinfo is None:
        moment = moment.tz_localize("UTC")

    new_york = moment.tz_convert("America/New_York")

    day = new_york.date()

    # Built from the calendar date so daylight-saving changes
    # cannot shift it by an hour.
    start = pd.Timestamp(f"{day.isoformat()} 17:00", tz="America/New_York")

    if start > new_york:
        previous = day - timedelta(days=1)
        start = pd.Timestamp(
            f"{previous.isoformat()} 17:00", tz="America/New_York"
        )

    return start.tz_convert("UTC")


def realized_result_since(deals, day_start, convert_times):
    """
    Money made or lost on closed activity since the day began.

    Adds profit, commission, swap and fees for every real trade
    deal. A positive number is a gain.

    Args:
        deals: Deals from MT5. Each needs time, type, profit,
            commission and swap (fee is optional).
        day_start: UTC timestamp when the trading day began.
        convert_times: Function that turns MT5 timestamps into UTC
            (the same one the data code uses).
    """

    trades = [deal for deal in deals if deal.type in TRADE_DEAL_TYPES]

    if not trades:
        return 0.0

    times = convert_times([deal.time for deal in trades])

    total = 0.0

    for deal, moment in zip(trades, times):

        if moment >= day_start:
            total += (
                deal.profit
                + deal.commission
                + deal.swap
                + getattr(deal, "fee", 0.0)
            )

    return float(total)


def daily_loss_from(realized, floating):
    """
    Today's loss as a positive number, or 0 if today is ahead.

    Counts open trades too, so a trade that is already deep in
    the red uses up part of the daily allowance.
    """

    loss = -(realized + floating)

    # Return a plain 0.0 rather than a negative zero, which would
    # print as "-0.00".
    return loss if loss > 0 else 0.0


def assumed_position_risk(balance):
    """
    Risk to assume for an open trade that has no stop-loss.

    Without a stop the real risk is unknown, so it is assumed to be
    the normal risk per trade.
    """

    return balance * cfg.RISK_PERCENTAGE / 100
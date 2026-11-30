# ==========================================
# FOREXAI: LIVE DATA TIMING CHECK
# ==========================================

# Shows how old the newest candle is for every currency
# pair and timeframe, so out-of-date MT5 history is easy
# to spot.
#
# This test is READ-ONLY. It never places trades.
#
# MT5 must be open and logged in to your demo account.
#
# Run it from the project root with:
#   python -m trading_engine.tests.test_live_data_timing
#
# Run it during trading hours (London or New York open).

import pandas as pd

from config import strategy_config as cfg
from data.market_data import get_watchlist_market_data


# ==========================================
# HELPERS
# ==========================================

def describe_candle(dataframe, timeframe, now):
    """
    Describe the newest candle of one timeframe.

    Returns:
        (text, open_time, close_time, is_stale)
    """

    if dataframe is None or dataframe.empty:
        return ("no data", None, None, True)

    open_time = pd.Timestamp(dataframe["time"].iloc[-1])

    if open_time.tzinfo is None:
        open_time = open_time.tz_localize("UTC")

    length = pd.Timedelta(minutes=cfg.TIMEFRAME_MINUTES[timeframe])
    close_time = open_time + length

    age_minutes = (now - open_time).total_seconds() / 60

    # A healthy completed candle is 1 to 2 candle-lengths old,
    # plus the grace period used by the evaluator.
    limit = 2 * cfg.TIMEFRAME_MINUTES[timeframe] + cfg.DATA_GRACE_MINUTES

    is_stale = age_minutes > limit or age_minutes < -1

    text = f"{open_time:%m-%d %H:%M} ({age_minutes:.0f}m)"

    return (text, open_time, close_time, is_stale)


# ==========================================
# LIVE DATA TIMING TEST
# ==========================================

def test_live_data_timing():

    print("\nStarting ForexAI live data timing check...")

    market_data = get_watchlist_market_data(
        number_of_candles=cfg.CANDLES_TO_FETCH
    )

    if market_data is None:
        raise RuntimeError(
            "Market data retrieval failed. "
            "Check that MT5 is open and connected."
        )

    now = pd.Timestamp.now(tz="UTC")

    print("\n==========================================")
    print("NEWEST COMPLETED CANDLE (UTC OPEN TIME)")
    print("==========================================")
    print(f"Current time (UTC): {now:%Y-%m-%d %H:%M}")
    print("Each cell shows: open time (age in minutes)\n")

    print(
        f"{'Pair':<8}{'M15':<22}{'H1':<22}{'H4':<22}Notes"
    )

    problem_pairs = 0

    for symbol, symbol_data in market_data.items():

        if not isinstance(symbol_data, dict):
            print(f"{symbol:<8}no data")
            problem_pairs += 1
            continue

        cells = {}
        notes = []

        for timeframe in ("M15", "H1", "H4"):

            text, open_time, close_time, is_stale = describe_candle(
                symbol_data.get(timeframe), timeframe, now
            )

            cells[timeframe] = (text, close_time)

            if is_stale:
                notes.append(f"{timeframe} STALE")

        # H4 and H1 must not be ahead of M15.
        m15_close = cells["M15"][1]

        for timeframe in ("H1", "H4"):

            close_time = cells[timeframe][1]

            if (
                m15_close is not None
                and close_time is not None
                and close_time > m15_close
            ):
                notes.append(f"{timeframe} AHEAD OF M15")

        if notes:
            problem_pairs += 1

        print(
            f"{symbol:<8}"
            f"{cells['M15'][0]:<22}"
            f"{cells['H1'][0]:<22}"
            f"{cells['H4'][0]:<22}"
            f"{', '.join(notes) if notes else 'OK'}"
        )

    print("\n==========================================")
    print("LIVE DATA TIMING SUMMARY")
    print("==========================================")
    print(f"Pairs checked: {len(market_data)}")
    print(f"Pairs with timing problems: {problem_pairs}")

    if problem_pairs == 0:
        print("\nAll candle history is current and lines up.")
    else:
        print(
            "\nPairs with problems have out-of-date or "
            "mismatched candle history in MT5."
        )

    print("\nLIVE DATA TIMING CHECK COMPLETED.")


if __name__ == "__main__":

    try:
        test_live_data_timing()

    except Exception as error:

        print("\nLIVE DATA TIMING CHECK FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise

# ==========================================
# FOREXAI: DOWNLOAD BACKTEST HISTORY
# ==========================================

# Downloads as much M15, H1 and H4 history as MetaTrader 5
# can provide (up to the years set in backtest_config.py) and
# saves it to CSV files for backtesting.
#
# It then reports how much history it actually found.
#
# This script is READ-ONLY. It never places trades.
#
# MT5 must be open and logged in to your demo account.
#
# Run it from the project root with:
#   python -m backtesting.download_history

import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import pandas as pd

from config import backtest_config as bcfg
from data.market_data import convert_broker_timestamps_to_utc
from data.data_validator import validate_market_data
from backtesting.history_store import (
    rates_to_frame,
    save_history,
    save_specs,
    weekly_open_hours
)


TIMEFRAMES = {
    "M15": mt5.TIMEFRAME_M15,
    "H1": mt5.TIMEFRAME_H1,
    "H4": mt5.TIMEFRAME_H4
}

# MT5 downloads missing history in the background, so the first
# request can return less than the second. Ask a few times until
# the number of candles stops growing.
MAX_ATTEMPTS = 6
WAIT_SECONDS = 3


# ==========================================
# HELPERS
# ==========================================

def fetch_rates(symbol, timeframe, bars_requested):
    """
    Ask MT5 for as many completed candles as it has.

    Position 1 skips the candle that is still forming.
    """

    best = None
    previous_count = -1

    for attempt in range(MAX_ATTEMPTS):

        rates = mt5.copy_rates_from_pos(
            symbol, timeframe, 1, bars_requested
        )

        count = 0 if rates is None else len(rates)

        if count > 0 and (best is None or count > len(best)):
            best = rates

        # Got everything that was asked for.
        if count >= bars_requested:
            break

        # The count stopped growing, so MT5 has nothing more.
        if count > 0 and count == previous_count:
            break

        previous_count = count

        time.sleep(WAIT_SECONDS)

    return best


def read_symbol_spec(symbol):
    """
    Symbol details the backtest needs to size positions:
    tick values and lot limits.
    """

    info = mt5.symbol_info(symbol)

    if info is None:
        return None

    return {
        "digits": int(info.digits),
        "point": float(info.point),
        "trade_tick_size": float(info.trade_tick_size),
        "trade_tick_value": float(info.trade_tick_value),
        "trade_tick_value_loss": float(info.trade_tick_value_loss),
        "volume_min": float(info.volume_min),
        "volume_max": float(info.volume_max),
        "volume_step": float(info.volume_step),
        "trade_contract_size": float(info.trade_contract_size),
        "trade_stops_level": int(info.trade_stops_level),
        "currency_profit": str(info.currency_profit)
    }


# ==========================================
# DOWNLOAD
# ==========================================

def download_history():

    print("\nStarting ForexAI history download...")
    print("This script is read-only. It never places trades.")

    if not mt5.initialize():
        raise RuntimeError(f"MT5 connection failed: {mt5.last_error()}")

    now = datetime.now(timezone.utc)

    # Download a little before the test period so the
    # indicators have time to settle.
    cutoff = pd.Timestamp(
        now - timedelta(
            days=365 * bcfg.HISTORY_YEARS + bcfg.EXTRA_HISTORY_DAYS
        )
    )

    coverage = []
    specs = {}
    weekly_hours = {}

    try:

        for symbol in bcfg.SYMBOLS:

            print(f"\nDownloading {symbol}...")

            if not mt5.symbol_select(symbol, True):
                print(f"  Could not select {symbol}. Skipping.")
                continue

            spec = read_symbol_spec(symbol)

            if spec is None:
                print(f"  No symbol information for {symbol}. Skipping.")
                continue

            specs[symbol] = spec

            for timeframe_name, timeframe in TIMEFRAMES.items():

                rates = fetch_rates(
                    symbol, timeframe, bcfg.BARS_REQUESTED[timeframe_name]
                )

                if rates is None:
                    print(f"  {timeframe_name}: no data received.")
                    continue

                try:
                    dataframe = rates_to_frame(
                        rates, convert_broker_timestamps_to_utc, cutoff
                    )
                except Exception as error:
                    print(
                        f"  {timeframe_name}: timestamp conversion "
                        f"failed: {error}"
                    )
                    continue

                if dataframe.empty:
                    print(f"  {timeframe_name}: no candles in range.")
                    continue

                # Check the candle prices (not the extra columns).
                validation = validate_market_data(
                    dataframe[["time", "open", "high", "low", "close"]]
                )

                save_history(dataframe, symbol, timeframe_name)

                first_time = dataframe["time"].iloc[0]
                last_time = dataframe["time"].iloc[-1]

                years = (last_time - first_time).days / 365.25

                coverage.append({
                    "symbol": symbol,
                    "timeframe": timeframe_name,
                    "bars": len(dataframe),
                    "first": first_time,
                    "last": last_time,
                    "years": years,
                    "valid": validation["valid"],
                    "errors": validation["errors"]
                })

                print(
                    f"  {timeframe_name}: {len(dataframe)} candles, "
                    f"{first_time:%Y-%m-%d} to {last_time:%Y-%m-%d} "
                    f"({years:.2f} years)"
                )

                if timeframe_name == "H1":
                    weekly_hours[symbol] = weekly_open_hours(dataframe)

    finally:

        mt5.shutdown()

    save_specs(specs)

    print_report(coverage, weekly_hours)


# ==========================================
# REPORT
# ==========================================

def print_report(coverage, weekly_hours):

    print("\n==========================================")
    print("HISTORY COVERAGE REPORT")
    print("==========================================")

    if not coverage:
        print("No history was downloaded.")
        return

    print(f"Requested: {bcfg.HISTORY_YEARS} years")
    print(
        f"\n{'Pair':<8}{'TF':<5}{'Candles':>9}  "
        f"{'From':<12}{'To':<12}{'Years':>6}  Data"
    )

    for row in coverage:

        status = "OK" if row["valid"] else "PROBLEMS"

        print(
            f"{row['symbol']:<8}{row['timeframe']:<5}{row['bars']:>9}  "
            f"{row['first']:%Y-%m-%d}  {row['last']:%Y-%m-%d}  "
            f"{row['years']:>5.2f}  {status}"
        )

    for row in coverage:
        if not row["valid"]:
            print(
                f"\nProblems in {row['symbol']} {row['timeframe']}: "
                f"{'; '.join(row['errors'])}"
            )

    # How much M15 history do we have? M15 limits the backtest.
    m15_years = [r["years"] for r in coverage if r["timeframe"] == "M15"]

    if m15_years:
        print(
            f"\nM15 history found: {min(m15_years):.2f} to "
            f"{max(m15_years):.2f} years "
            f"(requested {bcfg.HISTORY_YEARS})."
        )

        usable = max(min(m15_years) - bcfg.EXTRA_HISTORY_DAYS / 365.25, 0)

        print(
            f"After indicator warm-up, about {usable:.2f} years "
            f"can be backtested on every pair."
        )

    # Timestamp check.
    print("\n==========================================")
    print("TIMESTAMP CHECK (WEEKLY OPEN, NEW YORK HOUR)")
    print("==========================================")
    print(
        "The forex week opens at 17:00 New York time. If candle "
        "times convert to UTC correctly, nearly every weekend "
        "should show 17."
    )

    problems = False

    for symbol, hours in weekly_hours.items():

        print(f"{symbol:<8}{hours}")

        if any(hour != 17 for hour in hours):
            problems = True

    if problems:
        print(
            "\nSome weekends opened at a different hour. A few "
            "weeks per year can be off by one hour if your broker's "
            "clock changes on different dates than the code assumes. "
            "Send me this output and I will check it."
        )
    else:
        print("\nAll weekends opened at 17:00. Timestamps look right.")

    print("\nHISTORY DOWNLOAD COMPLETED.")


if __name__ == "__main__":

    try:
        download_history()

    except Exception as error:

        print("\nHISTORY DOWNLOAD FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
# ==========================================
# FOREXAI: SPREAD DIAGNOSTIC
# ==========================================

# Explains why so many signals are rejected for a wide spread.
#
# For every candle where trading is allowed, it compares the
# recorded spread with the stop-loss the strategy would use, and
# shows where the 10% limit is exceeded: by pair, by hour, and
# whether the cause is a wide spread or a tiny stop.
#
# Only the DEVELOPMENT period is used, so the locked-away holdout
# stays untouched.
#
# Download the history first:
#   python -m backtesting.download_history
#
# Then run (no MetaTrader needed):
#   python -m backtesting.diagnose_spreads
#
# This script is READ-ONLY. It never places trades.

import numpy as np
import pandas as pd

from backtesting.backtester import eligible_mask
from backtesting.data_loader import load_processed
from backtesting.history_store import load_specs
from backtesting.periods import describe_period, holdout_start
from config import backtest_config as bcfg
from config import strategy_config as cfg


def pip_size(spec):
    """One pip in price units (10 points on 5- and 3-digit prices)."""

    if spec["digits"] in (3, 5):
        return spec["point"] * 10

    return spec["point"]


def diagnose_spreads():

    print("\nStarting ForexAI spread diagnostic...")
    print("This script is read-only. It never places trades.")
    print(f"\nPeriod: {describe_period('dev')}")

    specs = load_specs()

    if not specs:
        raise RuntimeError(
            "No saved history found. "
            "Run: python -m backtesting.download_history"
        )

    boundary = holdout_start()

    pieces = []

    print(
        f"\n{'Pair':<8}{'Bars':>8}{'Zero':>7}{'Median':>8}{'90th':>7}"
        f"{'99th':>7}{'Stop':>7}{'Over 10%':>10}"
    )
    print(
        f"{'':<8}{'':>8}{'sprd':>7}{'sprd':>8}{'sprd':>7}"
        f"{'sprd':>7}{'median':>7}{'of stop':>10}"
    )

    for symbol in bcfg.SYMBOLS:

        if symbol not in specs:
            continue

        try:
            loaded = load_processed(symbol, log=print)
        except Exception as error:
            print(f"{symbol:<8}could not prepare the data: {error}")
            continue

        if loaded is None:
            print(f"{symbol:<8}history is missing")
            continue

        frames, spread_points = loaded

        m15 = frames["M15"]

        pip = pip_size(specs[symbol])
        point = specs[symbol]["point"]

        times = m15["time"]

        # Candles the evaluator can trade, in the development period.
        usable = (
            eligible_mask(times).astype(bool)
            & (times < boundary).to_numpy()
            & np.isfinite(m15["atr_14"].to_numpy(dtype=float))
            & (m15["atr_14"].to_numpy(dtype=float) > 0)
        )

        stop = (
            cfg.ATR_STOP_MULTIPLIER * m15["atr_14"].to_numpy(dtype=float)
        )

        spread_price = np.asarray(spread_points, dtype=float) * point

        table = pd.DataFrame({
            "symbol": symbol,
            "hour": (
                (times + pd.Timedelta(minutes=15))
                .dt.tz_convert("UTC").dt.hour.to_numpy()
            ),
            "spread_pips": spread_price / pip,
            "stop_pips": stop / pip,
            "ratio": spread_price / stop,
            "zero": np.asarray(spread_points) == 0
        })[usable]

        if table.empty:
            continue

        pieces.append(table)

        print(
            f"{symbol:<8}{len(table):>8}"
            f"{table['zero'].mean():>7.0%}"
            f"{table['spread_pips'].median():>8.1f}"
            f"{table['spread_pips'].quantile(0.90):>7.1f}"
            f"{table['spread_pips'].quantile(0.99):>7.1f}"
            f"{table['stop_pips'].median():>7.1f}"
            f"{(table['ratio'] > cfg.MAX_SPREAD_TO_STOP).mean():>10.1%}"
        )

    if not pieces:
        raise RuntimeError("No candles could be analysed.")

    everything = pd.concat(pieces, ignore_index=True)

    over = everything["ratio"] > cfg.MAX_SPREAD_TO_STOP

    print("\nSpreads and stops are in pips.")

    # ----------------------------------
    # By hour
    # ----------------------------------

    print("\n==========================================")
    print("SHARE OVER THE 10% LIMIT, BY HOUR (UTC)")
    print("==========================================")
    print(f"{'Hour':<6}{'Bars':>8}{'Over 10%':>10}{'Median stop':>13}"
          f"{'Median sprd':>13}")

    for hour, group in everything.groupby("hour"):

        print(
            f"{hour:02d}:00 {len(group):>8}"
            f"{(group['ratio'] > cfg.MAX_SPREAD_TO_STOP).mean():>10.1%}"
            f"{group['stop_pips'].median():>13.1f}"
            f"{group['spread_pips'].median():>13.2f}"
        )

    # ----------------------------------
    # What causes the rejections
    # ----------------------------------

    print("\n==========================================")
    print("WHAT CAUSES THE REJECTIONS")
    print("==========================================")

    rejected = everything[over]
    accepted = everything[~over]

    print(f"Candles over the limit: {over.mean():.1%}")

    if len(rejected) and len(accepted):

        print(
            f"Median stop: {rejected['stop_pips'].median():.1f} pips on "
            f"rejected candles, {accepted['stop_pips'].median():.1f} on "
            f"accepted ones."
        )
        print(
            f"Median spread: {rejected['spread_pips'].median():.2f} pips on "
            f"rejected candles, {accepted['spread_pips'].median():.2f} on "
            f"accepted ones."
        )

        # Would the candle pass if the spread were a typical one?
        typical = everything["spread_pips"].median()

        still_over = (
            rejected["spread_pips"].clip(upper=typical) / rejected["stop_pips"]
            > cfg.MAX_SPREAD_TO_STOP
        ).mean()

        print(
            f"\nIf rejected candles had the typical spread "
            f"({typical:.2f} pips), {still_over:.0%} of them would still "
            f"be over the limit."
        )
        print("A high number means the cause is a SMALL STOP.")
        print("A low number means the cause is a WIDE SPREAD.")

    print(
        f"\nCandles with a recorded spread of exactly zero: "
        f"{everything['zero'].mean():.0%}"
    )
    print(
        "A zero spread cannot be real (bid would equal ask), so the "
        "backtest probably UNDER-charges costs on those candles."
    )

    print("\nSPREAD DIAGNOSTIC COMPLETED.")


if __name__ == "__main__":

    try:
        diagnose_spreads()

    except Exception as error:

        print("\nSPREAD DIAGNOSTIC FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
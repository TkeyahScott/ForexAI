# ==========================================
# FOREXAI: RUN BACKTEST
# ==========================================

# Replays the saved history for every pair through the live
# evaluator and prints how Strategy 1.0 would have performed.
#
# Download the history first:
#   python -m backtesting.download_history
#
# Then run the backtest (no MetaTrader needed):
#   python -m backtesting.run_backtest            development period
#   python -m backtesting.run_backtest holdout    locked-away period
#   python -m backtesting.run_backtest all        everything
#
# The default is the DEVELOPMENT period, so the locked-away
# holdout is never opened by accident. Opening it asks for
# confirmation and is recorded.
#
# This script is READ-ONLY. It never places trades.

import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from backtesting.backtest_broker import BacktestBroker
from backtesting.backtester import (
    build_equity_curve,
    compute_statistics,
    group_statistics,
    max_concurrent_trades,
    run_symbol
)
from backtesting.data_loader import load_processed
from backtesting.history_store import load_specs
from backtesting.periods import (
    MODES,
    confirm_holdout_access,
    describe_period,
    resolve_period,
    uses_holdout
)
from config import backtest_config as bcfg
from config import strategy_config as cfg


# ==========================================
# PRINT HELPERS
# ==========================================

def format_profit_factor(value):
    return "no losses" if value == float("inf") else f"{value:.2f}"


def print_group_table(title, groups):
    """Print statistics for each group in one compact table."""

    print(f"\n{title}")
    print(
        f"{'':<12}{'Trades':>7}{'Win %':>8}{'Avg R':>8}"
        f"{'Total R':>9}{'Profit factor':>15}"
    )

    for name, stats in groups.items():

        if stats["trades"] == 0:
            continue

        print(
            f"{str(name):<12}{stats['trades']:>7}"
            f"{stats['win_rate']:>8.1%}{stats['expectancy_r']:>8.2f}"
            f"{stats['total_r']:>9.1f}"
            f"{format_profit_factor(stats['profit_factor']):>15}"
        )


# ==========================================
# BACKTEST
# ==========================================

def run_backtest(mode="dev"):

    print("\nStarting ForexAI backtest...")
    print("This script is read-only. It never places trades.")

    start_time, end_time = resolve_period(mode)

    if uses_holdout(mode) and not confirm_holdout_access(mode):
        print("\nCancelled. The holdout was not opened.")
        return

    print(f"\nPeriod: {describe_period(mode)}")

    specs = load_specs()

    if not specs:
        raise RuntimeError(
            "No saved history found. "
            "Run: python -m backtesting.download_history"
        )

    broker = BacktestBroker(specs, bcfg.START_BALANCE)

    all_trades = []
    signals = 0
    rejections = Counter()
    coverage = []

    for symbol in bcfg.SYMBOLS:

        print(f"\nTesting {symbol}...")

        if symbol not in specs:
            print("  No symbol details saved. Skipping.")
            continue

        try:
            loaded = load_processed(symbol, log=print)
        except Exception as error:
            print(f"  Could not prepare the data: {error}")
            continue

        if loaded is None:
            print("  History is missing. Skipping.")
            continue

        frames, spread_points = loaded

        print("  Replaying candles...")

        result = run_symbol(
            symbol,
            frames,
            spread_points,
            broker,
            specs[symbol]["point"],
            start_time=start_time,
            end_time=end_time
        )

        if result["tested_from"] is None:
            print("  Not enough history to test. Skipping.")
            continue

        all_trades.extend(result["trades"])
        signals += result["signals"]
        rejections.update(result["rejections"])

        coverage.append(result)

        print(
            f"  Tested {result['tested_from']:%Y-%m-%d} to "
            f"{result['tested_to']:%Y-%m-%d}: "
            f"{result['signals']} signals, "
            f"{len(result['trades'])} trades."
        )

    if not coverage:
        raise RuntimeError("No pair could be tested.")

    # ----------------------------------
    # Period tested
    # ----------------------------------

    first_day = min(r["tested_from"] for r in coverage)
    last_day = max(r["tested_to"] for r in coverage)

    days = max((last_day - first_day).days, 1)
    months = days / 30.44

    print("\n==========================================")
    print("BACKTEST REPORT")
    print("==========================================")

    print(f"Period: {describe_period(mode)}")
    print(
        f"Period tested: {first_day:%Y-%m-%d} to {last_day:%Y-%m-%d} "
        f"({days / 365.25:.2f} years)"
    )
    print(f"Pairs tested: {len(coverage)}")
    print(f"Starting balance: {bcfg.START_BALANCE:.2f}")
    print(f"Risk per trade: {cfg.RISK_PERCENTAGE}% of the starting balance")
    print(f"Spread limit: {cfg.MAX_SPREAD_TO_STOP:.0%} of the stop-loss")

    # ----------------------------------
    # How often does it fire?
    # ----------------------------------

    taken = len(all_trades)

    print("\n--- HOW OFTEN DOES STRATEGY 1.0 FIRE? ---")
    print(f"Entry signals found (before filters): {signals}")
    print(f"Signals rejected by the evaluator: {signals - taken}")
    print(f"Trades taken: {taken}")
    print(f"Trades per month (all pairs): {taken / months:.1f}")

    if rejections:
        print("\nWhy signals were rejected:")

        for reason, count in rejections.most_common():
            print(f"  {reason}: {count}")

    if taken == 0:
        print(
            "\nNo trades were taken, so there are no results to show."
        )
        return

    # ----------------------------------
    # Results
    # ----------------------------------

    stats = compute_statistics(all_trades, bcfg.START_BALANCE)

    print("\n--- RESULTS (ALL PAIRS) ---")
    print(f"Trades: {stats['trades']}")
    print(
        f"Winners: {stats['wins']}   Losers: {stats['losses']}   "
        f"Win rate: {stats['win_rate']:.1%}"
    )
    print(f"Average winner: {stats['average_win_r']:+.2f} R")
    print(f"Average loser: {stats['average_loss_r']:+.2f} R")
    print(f"Average result per trade: {stats['expectancy_r']:+.2f} R")
    print(f"Total: {stats['total_r']:+.1f} R")
    print(f"Profit factor: {format_profit_factor(stats['profit_factor'])}")
    print(
        f"Net profit: {stats['net_profit']:+.2f} "
        f"({stats['return_percent']:+.1f}% of starting balance)"
    )
    print(
        f"Worst drawdown: {stats['max_drawdown']:.2f} "
        f"({stats['max_drawdown_percent']:.1f}%)"
    )
    print(f"Longest losing streak: {stats['longest_losing_streak']} trades")
    print(f"Average time in a trade: {stats['average_hours_held']:.1f} hours")
    print(
        f"Most trades open at once: {max_concurrent_trades(all_trades)}"
    )

    print_group_table("--- BY PAIR ---", group_statistics(all_trades, "symbol"))
    print_group_table(
        "--- BY DIRECTION ---", group_statistics(all_trades, "direction")
    )
    print_group_table(
        "--- BY SESSION ---", group_statistics(all_trades, "session")
    )

    print("\nR = the amount risked on a trade. +2 R means a winner that")
    print("made twice what it risked. -1 R means the stop-loss was hit.")

    # ----------------------------------
    # Limits of this test
    # ----------------------------------

    print("\n--- WHAT THIS TEST DOES NOT INCLUDE ---")
    print("- Swap (overnight fees) and slippage.")
    print(
        f"- Commission is set to {bcfg.COMMISSION_PER_LOT} per lot "
        f"(change COMMISSION_PER_LOT in config/backtest_config.py)."
    )
    print("- Margin limits and limits on correlated pairs.")
    print("- Currency conversion changes over time: money results use")
    print("  today's tick values, so the R results are more reliable.")
    print("- These results are a first look. Changing settings until")
    print("  they look better on this same data would make them less")
    print("  trustworthy, not more.")

    # ----------------------------------
    # Save results
    # ----------------------------------

    folder = Path(bcfg.RESULTS_FOLDER)
    folder.mkdir(parents=True, exist_ok=True)

    trades_file = folder / f"trades_{mode}.csv"
    equity_file = folder / f"equity_curve_{mode}.csv"

    pd.DataFrame(all_trades).to_csv(trades_file, index=False)
    build_equity_curve(all_trades, bcfg.START_BALANCE).to_csv(
        equity_file, index=False
    )

    print(f"\nEvery trade was saved to {trades_file}")
    print(f"The account balance curve was saved to {equity_file}")

    print("\nBACKTEST COMPLETED.")


if __name__ == "__main__":

    chosen_mode = sys.argv[1] if len(sys.argv) > 1 else "dev"

    if chosen_mode not in MODES:
        raise SystemExit(
            f"Unknown period '{chosen_mode}'. "
            f"Use one of: {', '.join(MODES)}."
        )

    try:
        run_backtest(chosen_mode)

    except Exception as error:

        print("\nBACKTEST FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
# ==========================================
# FOREXAI: RUN RANDOM-ENTRY BASELINE
# ==========================================

# Compares Strategy 1.0 against random entries that use the SAME
# stop-loss, take-profit, spread filter, sessions and costs.
#
# If the strategy cannot clearly beat random entries, its entry
# rule has no edge, and changing settings will not create one.
#
# Download the history first:
#   python -m backtesting.download_history
#
# Then run:
#   python -m backtesting.run_baseline            development period
#   python -m backtesting.run_baseline holdout    locked-away period
#
# The default is the DEVELOPMENT period. Opening the holdout asks
# for confirmation and is recorded.
#
# This script is READ-ONLY. It never places trades.
#
# It takes several minutes: the strategy is replayed once and each
# baseline is replayed once per seed.

import sys

from backtesting.backtest_broker import BacktestBroker
from backtesting.backtester import run_symbol
from backtesting.baseline import (
    RandomSignals,
    compare_to_baseline,
    entry_probability,
    summarize_results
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


def profit_factor(r_values):
    """Money won divided by money lost, in R."""

    wins = sum(value for value in r_values if value > 0)
    losses = -sum(value for value in r_values if value < 0)

    if losses == 0:
        return float("inf")

    return wins / losses


def format_result(label, r_values, runs=1):
    """One line of the comparison table."""

    summary = summarize_results(r_values)

    pf = profit_factor(r_values)

    pf_text = "no losses" if pf == float("inf") else f"{pf:.2f}"

    trades = summary["trades"] / runs

    return (
        f"{label:<26}{trades:>8.0f}{summary['win_rate']:>8.1%}"
        f"{summary['mean']:>+9.3f}{summary['standard_error']:>9.3f}"
        f"{pf_text:>10}"
    )


def run_baseline(mode="dev"):

    print("\nStarting ForexAI random-entry baseline...")
    print("This script is read-only. It never places trades.")

    start_time, end_time = resolve_period(mode)

    if uses_holdout(mode) and not confirm_holdout_access(mode):
        print("\nCancelled. The holdout was not opened.")
        return

    print(f"\nPeriod: {describe_period(mode)}")
    print(f"Baseline seeds: {bcfg.BASELINE_SEEDS}")

    specs = load_specs()

    if not specs:
        raise RuntimeError(
            "No saved history found. "
            "Run: python -m backtesting.download_history"
        )

    broker = BacktestBroker(specs, bcfg.START_BALANCE)

    strategy_r = []
    random_r = {seed: [] for seed in bcfg.BASELINE_SEEDS}
    trend_r = {seed: [] for seed in bcfg.BASELINE_SEEDS}

    tested = 0

    for symbol in bcfg.SYMBOLS:

        print(f"\n{symbol}...")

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

        point = specs[symbol]["point"]

        def replay(signal_source=None):
            return run_symbol(
                symbol, frames, spread_points, broker, point,
                start_time=start_time, end_time=end_time,
                signal_source=signal_source
            )

        # The real strategy.
        strategy = replay()

        if strategy["tested_from"] is None:
            print("  Not enough history in this period. Skipping.")
            continue

        tested += 1

        strategy_r.extend(t["r_multiple"] for t in strategy["trades"])

        # How often a random entry should happen so the baselines
        # trade about as often as the strategy did.
        random_probability = entry_probability(
            strategy["signals"], strategy["eligible_bars"]
        )

        # Count the candles where H4 and H1 agree (no trades taken).
        scout = RandomSignals(0.0, seed=0, trend_only=True)
        replay(scout)

        trend_probability = entry_probability(
            strategy["signals"], scout.eligible
        )

        for seed in bcfg.BASELINE_SEEDS:

            random_run = replay(
                RandomSignals(random_probability, seed)
            )

            trend_run = replay(
                RandomSignals(trend_probability, seed, trend_only=True)
            )

            random_r[seed].extend(
                t["r_multiple"] for t in random_run["trades"]
            )
            trend_r[seed].extend(
                t["r_multiple"] for t in trend_run["trades"]
            )

        print(
            f"  Strategy: {len(strategy['trades'])} trades from "
            f"{strategy['signals']} signals."
        )

    if tested == 0:
        raise RuntimeError("No pair could be tested.")

    random_runs = [random_r[seed] for seed in bcfg.BASELINE_SEEDS]
    trend_runs = [trend_r[seed] for seed in bcfg.BASELINE_SEEDS]

    # ----------------------------------
    # Report
    # ----------------------------------

    print("\n==========================================")
    print("RANDOM-ENTRY BASELINE REPORT")
    print("==========================================")
    print(f"Period: {describe_period(mode)}")
    print(f"Pairs tested: {tested}")
    print(
        f"Every version uses a {cfg.ATR_STOP_MULTIPLIER} x ATR stop, "
        f"a {cfg.RISK_REWARD_RATIO}:1 target and the same "
        f"{cfg.MAX_SPREAD_TO_STOP:.0%} spread rule."
    )

    print(
        f"\n{'':<26}{'Trades':>8}{'Win %':>8}"
        f"{'Avg R':>9}{'+/-':>9}{'Profit f.':>10}"
    )

    print(format_result("Strategy 1.0", strategy_r))

    pooled_random = [value for run in random_runs for value in run]
    pooled_trend = [value for run in trend_runs for value in run]

    runs = len(bcfg.BASELINE_SEEDS)

    print(format_result("Random direction", pooled_random, runs))
    print(format_result("Trend only, random timing", pooled_trend, runs))

    print("\nTrades for the baselines are the average per seed.")
    print("'+/-' is one standard error: the average could easily be")
    print("off by about twice that just from luck.")

    # ----------------------------------
    # Verdicts
    # ----------------------------------

    def describe(title, comparison):

        print(f"\n{title}")

        if "z" not in comparison:
            print(f"  {comparison['verdict']}")
            return

        print(
            f"  Strategy {comparison['strategy_mean']:+.3f} R "
            f"vs baseline {comparison['baseline_mean']:+.3f} R "
            f"(seeds ranged {comparison['baseline_low']:+.3f} to "
            f"{comparison['baseline_high']:+.3f})"
        )
        print(
            f"  Difference {comparison['difference']:+.3f} R, "
            f"{comparison['z']:+.1f} standard errors apart."
        )
        print(f"  Verdict: {comparison['verdict']}")

    print("\n==========================================")
    print("WHAT THE COMPARISON SAYS")
    print("==========================================")

    describe(
        "Strategy 1.0 vs RANDOM DIRECTION:",
        compare_to_baseline(strategy_r, random_runs)
    )

    describe(
        "Strategy 1.0 vs TREND ONLY (random timing):",
        compare_to_baseline(strategy_r, trend_runs)
    )

    describe(
        "TREND ONLY vs RANDOM DIRECTION (value of the trend filter):",
        compare_to_baseline(trend_runs[0], random_runs)
    )

    strategy_summary = summarize_results(strategy_r)

    print("\n--- HOW TO READ THIS ---")
    print("- Beating random entries is NOT the same as being profitable.")
    print("  A positive average R is what makes money.")
    print("- 'Not clearly different' means any gap could be luck.")
    print(
        f"- Strategy 1.0 average: {strategy_summary['mean']:+.3f} R "
        f"(+/- {strategy_summary['standard_error']:.3f})."
    )
    print("- Trades on different pairs often move together, so the real")
    print("  uncertainty is somewhat larger than the +/- shown.")

    print("\nRANDOM-ENTRY BASELINE COMPLETED.")


if __name__ == "__main__":

    chosen_mode = sys.argv[1] if len(sys.argv) > 1 else "dev"

    if chosen_mode not in MODES:
        raise SystemExit(
            f"Unknown period '{chosen_mode}'. "
            f"Use one of: {', '.join(MODES)}."
        )

    try:
        run_baseline(chosen_mode)

    except Exception as error:

        print("\nRANDOM-ENTRY BASELINE FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
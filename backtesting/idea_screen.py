# ==========================================
# FOREXAI: IDEA SCREEN (STRATEGY 2)
# ==========================================

# Tests the five registered entry ideas (see ideas.py) the same
# way as the signal quality check: how far does price travel in the
# idea's direction over the next 1, 2, 4 and 8 hours, in ATR units?
#
# Then it makes the result harder to fool:
#
#   - The spread is subtracted from every sample.
#   - With 5 ideas and 4 time windows (20 tests), some will look
#     good by luck, so the pass mark is high (3.5 standard errors).
#   - The result must be positive in at least 75% of the pairs.
#   - The result must be positive in BOTH halves of the period.
#
# For ideas that pass, it also measures how far price typically
# ran for and against each signal, which is what stop-loss and
# take-profit levels should be built from.
#
# Download the history first:
#   python -m backtesting.download_history
#
# Then run (no MetaTrader needed):
#   python -m backtesting.idea_screen            development period
#   python -m backtesting.idea_screen holdout    locked-away period
#
# The default is the DEVELOPMENT period. Opening the holdout asks
# for confirmation and is recorded.
#
# This script is READ-ONLY. It never places trades.

import math
import sys
from statistics import NormalDist

import numpy as np
import pandas as pd

from backtesting.data_loader import load_processed
from backtesting.history_store import load_specs
from backtesting.ideas import IDEAS, build_context
from backtesting.periods import (
    MODES,
    confirm_holdout_access,
    describe_period,
    resolve_period,
    uses_holdout
)
from backtesting.signal_quality import HORIZONS, forward_moves, thin_indices
from config import backtest_config as bcfg


# ==========================================
# PASS MARK
# ==========================================

# Standard errors above zero (after the spread) an idea needs.
REQUIRED_Z = 3.5

# Fewest samples an idea needs to be judged at all.
MIN_SAMPLES = 200

# Share of pairs (with enough samples) that must be positive.
MIN_PAIR_SHARE = 0.75

# A pair needs this many samples to count as a vote.
MIN_PAIR_SAMPLES = 30

# Fewest pairs that must have enough samples.
MIN_PAIRS = 4

M15_MINUTES = 15

COLUMNS = ["move", "cost", "mfe", "mae", "symbol", "time_ns"]


# ==========================================
# MEASURING
# ==========================================

def excursions(highs, lows, closes, atr, indices, directions, horizon):
    """
    How far price ran for and against each signal.

    For each signal candle, over the next `horizon` candles:
        favorable = the best price reached in the signal's direction
        adverse   = the worst price reached against it
    both measured from the signal candle's close, in ATR units.

    Returns:
        (favorable, adverse) as arrays.
    """

    favorable = []
    adverse = []

    for index, direction in zip(indices, directions):

        window_high = highs[index + 1:index + horizon + 1].max()
        window_low = lows[index + 1:index + horizon + 1].min()

        entry = closes[index]

        if direction == 1:
            best = window_high - entry
            worst = entry - window_low
        else:
            best = entry - window_low
            worst = window_high - entry

        favorable.append(max(best, 0.0) / atr[index])
        adverse.append(max(worst, 0.0) / atr[index])

    return np.array(favorable), np.array(adverse)


def collect_idea_samples(ctx, symbol, horizons=None, ideas=None):
    """
    Measure every idea on one pair.

    Returns:
        dict of {(idea key, horizon): DataFrame} where each row is
        one signal, and a dict of {idea key: signals before thinning}.
    """

    horizons = horizons or HORIZONS
    ideas = ideas or IDEAS

    tables = {}
    signals = {}

    for key, title, finder in ideas:

        found = finder(ctx)

        signals[key] = len(found)

        indices = sorted(found)

        for horizon in horizons:

            # Skip signals that would overlap in time.
            kept = thin_indices(indices, horizon)

            moves, used = forward_moves(
                ctx.closes, ctx.atr, kept,
                [found[i] for i in kept], horizon, ctx.limit
            )

            directions = [found[i] for i in used]

            if len(used):
                favorable, adverse = excursions(
                    ctx.highs, ctx.lows, ctx.closes, ctx.atr,
                    used, directions, horizon
                )
            else:
                favorable = adverse = np.array([])

            tables[(key, horizon)] = pd.DataFrame({
                "move": moves,
                "cost": ctx.spread_atr[used] if len(used) else [],
                "mfe": favorable,
                "mae": adverse,
                "symbol": symbol,
                "time_ns": ctx.time_ns[used] if len(used) else []
            }, columns=COLUMNS)

    return tables, signals


# ==========================================
# JUDGING
# ==========================================

def evaluate_samples(frame, split_ns):
    """
    Judge one idea at one time window.

    Args:
        frame: DataFrame of samples (see COLUMNS).
        split_ns: Time dividing the period into two halves.

    Returns:
        dict with the averages, the tests, and whether it passed.
    """

    count = len(frame)

    result = {
        "samples": count,
        "gross_mean": 0.0,
        "gross_z": 0.0,
        "net_mean": 0.0,
        "net_z": 0.0,
        "pairs_positive": 0,
        "pairs_counted": 0,
        "first_half": None,
        "second_half": None,
        "passed": False,
        "reasons": []
    }

    if count == 0:
        result["reasons"].append("no samples")
        return result

    net = frame["move"] - frame["cost"]

    result["gross_mean"] = float(frame["move"].mean())
    result["net_mean"] = float(net.mean())

    spread = net.std(ddof=1) if count > 1 else 0.0

    error = spread / math.sqrt(count)

    # Samples that barely vary give a meaningless score, so treat an
    # error this tiny as zero rather than dividing by it.
    result["net_z"] = (
        result["net_mean"] / error if error > 1e-9 else 0.0
    )

    # The same score before the spread is taken off.
    gross_error = (
        frame["move"].std(ddof=1) / math.sqrt(count) if count > 1 else 0.0
    )

    result["gross_z"] = (
        result["gross_mean"] / gross_error if gross_error > 1e-9 else 0.0
    )

    # Each pair gets a vote.
    by_pair = net.groupby(frame["symbol"])

    counted = [
        group.mean() for _, group in by_pair if len(group) >= MIN_PAIR_SAMPLES
    ]

    result["pairs_counted"] = len(counted)
    result["pairs_positive"] = sum(1 for mean in counted if mean > 0)

    # Each half of the period gets a vote.
    first = net[frame["time_ns"] < split_ns]
    second = net[frame["time_ns"] >= split_ns]

    if len(first) >= MIN_PAIR_SAMPLES:
        result["first_half"] = float(first.mean())

    if len(second) >= MIN_PAIR_SAMPLES:
        result["second_half"] = float(second.mean())

    reasons = result["reasons"]

    if count < MIN_SAMPLES:
        reasons.append(f"only {count} samples")

    if result["net_mean"] <= 0:
        reasons.append("average is not positive after the spread")

    elif result["net_z"] < REQUIRED_Z:
        reasons.append(
            f"only {result['net_z']:.1f} standard errors above zero"
        )

    if result["pairs_counted"] < MIN_PAIRS:
        reasons.append("too few pairs with enough samples")

    elif (
        result["pairs_positive"] / result["pairs_counted"] < MIN_PAIR_SHARE
    ):
        reasons.append(
            f"positive on only {result['pairs_positive']} of "
            f"{result['pairs_counted']} pairs"
        )

    for name, value in (
        ("first", result["first_half"]), ("second", result["second_half"])
    ):
        if value is None:
            reasons.append(f"too few samples in the {name} half")
        elif value <= 0:
            reasons.append(f"not positive in the {name} half")

    result["passed"] = not reasons

    return result


def required_z_for_tests(tests, error_rate=0.05):
    """
    The z-score luck alone would exceed in one screen out of
    1/error_rate, given this many separate tests.
    """

    return NormalDist().inv_cdf(1 - error_rate / (2 * tests))


# ==========================================
# RUN
# ==========================================

def run_idea_screen(mode="dev"):

    print("\nStarting ForexAI idea screen...")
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

    pooled = {
        (key, horizon): []
        for key, _, _ in IDEAS
        for horizon in HORIZONS
    }

    signals = {key: 0 for key, _, _ in IDEAS}
    spread_costs = []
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

        ctx = build_context(
            frames, spread_points, specs[symbol]["point"],
            start_time=start_time, end_time=end_time
        )

        if ctx is None:
            print("  Nothing to test in this period. Skipping.")
            continue

        tested += 1

        tables, counts = collect_idea_samples(ctx, symbol)

        for combination, table in tables.items():
            pooled[combination].append(table)

        for key, count in counts.items():
            signals[key] += count

        spread_costs.extend(ctx.spread_atr[ctx.candidates])

        print(
            "  " + ", ".join(f"{counts[key]}" for key, _, _ in IDEAS)
            + " signals (in idea order)."
        )

    if tested == 0:
        raise RuntimeError("No pair could be tested.")

    frames_by_combination = {
        combination: (
            pd.concat(tables, ignore_index=True)
            if tables else pd.DataFrame(columns=COLUMNS)
        )
        for combination, tables in pooled.items()
    }

    # Split the period in half by time.
    time_columns = [
        frame["time_ns"] for frame in frames_by_combination.values()
        if len(frame)
    ]

    if not time_columns:
        raise RuntimeError("None of the ideas produced a signal.")

    all_times = pd.concat(time_columns)

    split_ns = int((all_times.min() + all_times.max()) / 2)

    results = {
        combination: evaluate_samples(frame, split_ns)
        for combination, frame in frames_by_combination.items()
    }

    # ----------------------------------
    # Report
    # ----------------------------------

    tests = len(IDEAS) * len(HORIZONS)

    print("\n==========================================")
    print("IDEA SCREEN REPORT")
    print("==========================================")
    print(f"Period: {describe_period(mode)}")
    print(f"Pairs tested: {tested}")

    print(
        f"\n{tests} separate tests were run, so some will look good by "
        f"luck. Luck alone would beat {required_z_for_tests(tests):.1f} "
        f"standard errors in about 1 screen out of 20. The pass mark is "
        f"{REQUIRED_Z}, stricter than that, because the late-day idea "
        f"came from looking at earlier results."
    )

    if spread_costs:
        print(
            f"\nThe spread is subtracted from every sample (typically "
            f"{float(np.nanmedian(spread_costs)):.2f} ATR)."
        )

    print(
        f"\nTo pass, an idea needs ALL of: {REQUIRED_Z}+ standard errors "
        f"above zero after the spread, at least {MIN_SAMPLES} samples, "
        f"positive on {MIN_PAIR_SHARE:.0%}+ of pairs, and positive in "
        f"both halves of the period."
    )

    print(
        f"\n{'Idea':<30}{'Window':<9}{'Samples':>8}{'Avg move':>10}"
        f"{'After spr.':>11}{'z':>6}{'Pairs':>7}{'Halves':>8}  Result"
    )

    for key, title, _ in IDEAS:

        for horizon, window in HORIZONS.items():

            outcome = results[(key, horizon)]

            if outcome["pairs_counted"]:
                pairs = (
                    f"{outcome['pairs_positive']}/{outcome['pairs_counted']}"
                )
            else:
                pairs = "-"

            def sign(value):
                return "-" if value is None else "+" if value > 0 else "x"

            halves = (
                f"{sign(outcome['first_half'])}/{sign(outcome['second_half'])}"
            )

            print(
                f"{title if horizon == 4 else '':<30}{window:<9}"
                f"{outcome['samples']:>8}{outcome['gross_mean']:>+10.3f}"
                f"{outcome['net_mean']:>+11.3f}{outcome['net_z']:>6.1f}"
                f"{pairs:>7}{halves:>8}  "
                f"{'PASS' if outcome['passed'] else 'no'}"
            )

        print()

    print("Moves are in ATR units. Halves: + positive, x not positive.")

    # ----------------------------------
    # Verdict
    # ----------------------------------

    passed = [
        (key, horizon)
        for key, _, _ in IDEAS
        for horizon in HORIZONS
        if results[(key, horizon)]["passed"]
    ]

    titles = {key: title for key, title, _ in IDEAS}

    print("\n==========================================")
    print("WHAT THE SCREEN SAYS")
    print("==========================================")

    if not passed:

        print("\nNo idea passed.")

        for key, title, _ in IDEAS:

            best = max(
                HORIZONS, key=lambda h: results[(key, h)]["net_z"]
            )

            outcome = results[(key, best)]

            print(
                f"\n{title}: closest at {HORIZONS[best]} "
                f"({outcome['net_z']:+.1f} standard errors after the "
                f"spread)."
            )

            for reason in outcome["reasons"]:
                print(f"  - {reason}")

        against_before_spread = [
            (key, horizon)
            for key, _, _ in IDEAS
            for horizon in HORIZONS
            if results[(key, horizon)]["gross_z"] <= -REQUIRED_Z
        ]

        negative_after_spread = sum(
            1 for outcome in results.values()
            if outcome["net_z"] <= -REQUIRED_Z
        )

        if negative_after_spread:

            print(
                f"\n{negative_after_spread} of the {tests} tests were "
                f"clearly negative AFTER the spread. When the average "
                f"move is close to zero, the spread alone makes a "
                f"trade lose money, so this mostly measures costs."
            )

        if against_before_spread:

            print(
                "\nThese moved clearly AGAINST their direction even "
                "BEFORE the spread was taken off:"
            )

            for key, horizon in against_before_spread:
                print(
                    f"  {titles[key]} at {HORIZONS[horizon]} "
                    f"({results[(key, horizon)]['gross_z']:+.1f} standard "
                    f"errors, average {results[(key, horizon)]['gross_mean']:+.3f} ATR)"
                )

            print(
                "Doing the opposite is a NEW idea chosen after seeing "
                "this data. It would need to be written down and tested "
                "on data it has never seen, not simply flipped. Picking "
                "the most extreme result out of 20 also exaggerates it."
            )

        print(
            "\nThe honest next step is a new kind of idea, not new "
            "settings for these ones."
        )

    else:

        print(f"\n{len(passed)} combination(s) passed.")

        for key, horizon in passed:

            outcome = results[(key, horizon)]
            frame = frames_by_combination[(key, horizon)]

            print(
                f"\n{titles[key]} at {HORIZONS[horizon]}: "
                f"{outcome['net_mean']:+.3f} ATR per trade after the "
                f"spread ({outcome['net_z']:+.1f} standard errors)."
            )

            print(
                "  How far price ran, in ATR, "
                "over the same window (25th / 50th / 75th / 90th percentile):"
            )

            for label, column in (
                ("in the signal's favor", "mfe"),
                ("against the signal", "mae")
            ):
                values = np.percentile(frame[column], [25, 50, 75, 90])

                print(
                    f"    {label:<24}"
                    + "  ".join(f"{value:5.2f}" for value in values)
                )

            print(
                "  A stop-loss beyond the 'against' 75th percentile would "
                "have survived three signals in four. A target near the "
                "'in favor' median would have been reached half the time."
            )

        print(
            "\nPassing the screen is not proof. The next step is a "
            "backtest with stops and costs on the development period, "
            "then ONE look at the holdout."
        )

    print("\nIDEA SCREEN COMPLETED.")


if __name__ == "__main__":

    chosen_mode = sys.argv[1] if len(sys.argv) > 1 else "dev"

    if chosen_mode not in MODES:
        raise SystemExit(
            f"Unknown period '{chosen_mode}'. "
            f"Use one of: {', '.join(MODES)}."
        )

    try:
        run_idea_screen(chosen_mode)

    except Exception as error:

        print("\nIDEA SCREEN FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
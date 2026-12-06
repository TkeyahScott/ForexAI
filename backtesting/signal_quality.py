# ==========================================
# FOREXAI: SIGNAL QUALITY CHECK
# ==========================================

# Asks the most basic question about an entry rule:
#
#   After the signal, does price move in the signal's direction
#   more than it would by chance?
#
# It ignores stop-losses, take-profits, spreads and position
# sizes. It simply measures how far price travelled in the
# signal's direction over the next 1, 2, 4 and 8 hours, in units
# of that pair's M15 ATR (a typical 15-minute candle range).
#
# Because nothing else gets in the way, it is a much more
# sensitive test than win rate. It compares three things:
#
#   STRATEGY      Candles where Strategy 1.0 gives BUY or SELL.
#   TREND ONLY    Every tradable candle where the H4 and H1
#                 trends agree, in the trend's direction.
#   RANDOM        Every tradable candle, random direction.
#                 This should average about zero.
#
# To keep the samples independent, a signal is only counted if
# the previous counted one is at least as far back as the time
# window being measured.
#
# Download the history first:
#   python -m backtesting.download_history
#
# Then run (no MetaTrader needed):
#   python -m backtesting.signal_quality            development period
#   python -m backtesting.signal_quality holdout    locked-away period
#
# The default is the DEVELOPMENT period. Opening the holdout asks
# for confirmation and is recorded.
#
# This script is READ-ONLY. It never places trades.

import math
import sys

import numpy as np

from analysis.trade_analyzer import analyze_market
from backtesting.backtester import (
    eligible_mask,
    prepare_window,
    session_label
)
from backtesting.baseline import summarize_results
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


# Candles ahead to measure, and what that is in clock time.
HORIZONS = {
    4: "1 hour",
    8: "2 hours",
    16: "4 hours",
    32: "8 hours"
}

# The horizon used for the session breakdown.
SESSION_HORIZON = 16

M15_MINUTES = 15

GROUPS = ("strategy", "trend", "random")


# ==========================================
# BUILDING BLOCKS
# ==========================================

def thin_indices(indices, gap):
    """
    Keep a candle only if it is at least `gap` candles after the
    previously kept one, so measured windows do not overlap.
    """

    kept = []
    last = None

    for index in indices:

        if last is None or index - last >= gap:
            kept.append(int(index))
            last = index

    return np.array(kept, dtype=int)


def forward_moves(closes, atr, indices, directions, horizon, limit):
    """
    How far price moved in the signal's direction.

    Measured from the close of the signal candle to the close
    `horizon` candles later, divided by the signal candle's ATR.
    A positive number means price moved the way the signal said.

    Candles whose later close falls outside the tested window are
    left out, so no later prices leak in.

    Returns:
        (moves, indices actually used)
    """

    indices = np.asarray(indices, dtype=int)
    directions = np.asarray(directions, dtype=float)

    if len(indices) == 0:
        return np.array([]), indices

    usable = (indices + horizon < limit) & (atr[indices] > 0)

    indices = indices[usable]
    directions = directions[usable]

    moves = (
        (closes[indices + horizon] - closes[indices])
        * directions
        / atr[indices]
    )

    return moves, indices


def classify_candles(frames, candidates, h1_index, h4_index):
    """
    For each candle, what Strategy 1.0 says and which way the
    higher-timeframe trend points.

    Returns:
        (signal, trend) as dicts of {candle index: +1, -1 or 0}.
        +1 means BUY or bullish, -1 means SELL or bearish.
    """

    m15 = frames["M15"]
    h1 = frames["H1"]
    h4 = frames["H4"]

    signal = {}
    trend = {}

    for i in candidates:

        k1 = int(h1_index[i])
        k4 = int(h4_index[i])

        # The analyzer only reads the latest candle of each timeframe.
        analysis = analyze_market(
            h4.iloc[k4:k4 + 1],
            h1.iloc[k1:k1 + 1],
            m15.iloc[i:i + 1]
        )

        entry = analysis["entry_signal"]

        signal[i] = 1 if entry == "BUY" else -1 if entry == "SELL" else 0

        h4_trend = analysis["h4_trend"]

        if h4_trend != "NEUTRAL" and h4_trend == analysis["h1_trend"]:
            trend[i] = 1 if h4_trend == "BULLISH" else -1
        else:
            trend[i] = 0

    return signal, trend


# ==========================================
# SAMPLES FOR ONE PAIR
# ==========================================

def collect_samples(
    frames,
    spread_points,
    point,
    start_time=None,
    end_time=None,
    seed=0,
    horizons=None
):
    """
    Measure forward moves after Strategy 1.0 signals, trend-only
    candles and random candles for one pair.

    Returns:
        dict with:
            "horizons": {horizon: {group: moves, "sessions": {group: labels}}}
            "signals": signals found before thinning
            "spread_atr": spread of every tradable candle in ATR units
        or None if there is nothing to test.
    """

    horizons = horizons or HORIZONS

    window = prepare_window(frames, start_time, end_time)

    ready = window["ready"]
    limit = window["limit"]

    if len(ready) == 0:
        return None

    m15 = frames["M15"]

    closes = m15["close"].to_numpy(dtype=float)
    atr = m15["atr_14"].to_numpy(dtype=float)
    times = m15["time"]

    tradable = eligible_mask(times)

    candidates = [int(i) for i in ready if tradable[i]]

    if not candidates:
        return None

    signal, trend = classify_candles(
        frames, candidates, window["h1_index"], window["h4_index"]
    )

    random = np.random.default_rng(seed)

    result = {
        "horizons": {},
        "signals": sum(1 for i in candidates if signal[i] != 0),
        "spread_atr": (
            np.asarray(spread_points, dtype=float)[candidates] * point
            / atr[candidates]
        )
    }

    def label(index):
        close_time = times.iloc[index] + np.timedelta64(M15_MINUTES, "m")
        return session_label(close_time)

    for horizon in horizons:

        groups = {}

        signal_indices = [i for i in candidates if signal[i] != 0]
        trend_indices = [i for i in candidates if trend[i] != 0]

        # Strategy 1.0 signals.
        kept = thin_indices(signal_indices, horizon)
        moves, used = forward_moves(
            closes, atr, kept,
            [signal[i] for i in kept], horizon, limit
        )
        groups["strategy"] = (moves, used)

        # Trend direction on every candle where the timeframes agree.
        kept = thin_indices(trend_indices, horizon)
        moves, used = forward_moves(
            closes, atr, kept,
            [trend[i] for i in kept], horizon, limit
        )
        groups["trend"] = (moves, used)

        # Random direction on every tradable candle.
        kept = thin_indices(candidates, horizon)
        moves, used = forward_moves(
            closes, atr, kept,
            random.choice([-1, 1], size=len(kept)), horizon, limit
        )
        groups["random"] = (moves, used)

        result["horizons"][horizon] = {
            name: moves for name, (moves, used) in groups.items()
        }

        result["horizons"][horizon]["sessions"] = {
            name: [label(int(i)) for i in used]
            for name, (moves, used) in groups.items()
        }

    return result


# ==========================================
# COMPARISONS
# ==========================================

def z_score(summary_a, summary_b=None):
    """
    How many standard errors a result is from zero (one result),
    or from another result (two).
    """

    if summary_b is None:
        error = summary_a["standard_error"]
        difference = summary_a["mean"]
    else:
        error = math.sqrt(
            summary_a["standard_error"] ** 2
            + summary_b["standard_error"] ** 2
        )
        difference = summary_a["mean"] - summary_b["mean"]

    return difference / error if error > 0 else 0.0


def describe_direction(z):
    """Plain wording for how far a result is from zero."""

    if z >= 2:
        return "price moved WITH the signal more than chance"

    if z <= -2:
        return "price moved AGAINST the signal"

    return "no clear movement either way"


def describe_difference(z, other):
    """Plain wording for how two results compare."""

    if z >= 2:
        return f"BETTER than {other}"

    if z <= -2:
        return f"WORSE than {other}"

    return f"NOT CLEARLY DIFFERENT from {other}"


# ==========================================
# RUN
# ==========================================

def run_signal_quality(mode="dev"):

    print("\nStarting ForexAI signal quality check...")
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
        horizon: {
            **{group: [] for group in GROUPS},
            "sessions": {group: [] for group in GROUPS}
        }
        for horizon in HORIZONS
    }

    spread_atr = []
    signals = 0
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

        samples = collect_samples(
            frames,
            spread_points,
            specs[symbol]["point"],
            start_time=start_time,
            end_time=end_time,
            seed=bcfg.BASELINE_SEEDS[0]
        )

        if samples is None:
            print("  Nothing to test in this period. Skipping.")
            continue

        tested += 1
        signals += samples["signals"]
        spread_atr.extend(samples["spread_atr"])

        for horizon, groups in samples["horizons"].items():
            for group in GROUPS:
                pooled[horizon][group].extend(groups[group])
                pooled[horizon]["sessions"][group].extend(
                    groups["sessions"][group]
                )

        print(f"  {samples['signals']} Strategy 1.0 signals.")

    if tested == 0:
        raise RuntimeError("No pair could be tested.")

    # ----------------------------------
    # Report
    # ----------------------------------

    print("\n==========================================")
    print("SIGNAL QUALITY REPORT")
    print("==========================================")
    print(f"Period: {describe_period(mode)}")
    print(f"Pairs tested: {tested}")
    print(f"Strategy 1.0 signals found: {signals}")

    print(
        "\nEach number is how far price moved in the signal's "
        "direction after the signal candle closed, in ATR units "
        "(one ATR is a typical 15-minute candle range). Positive "
        "means price went the way the signal said. Stop-losses, "
        "targets and costs are ignored."
    )

    labels = {
        "strategy": "Strategy 1.0",
        "trend": "Trend only",
        "random": "Random direction"
    }

    print(
        f"\n{'Horizon':<10}{'Entry rule':<20}{'Samples':>9}"
        f"{'Avg move':>10}{'+/-':>8}{'Went with':>11}"
    )

    summaries = {}

    for horizon, name in HORIZONS.items():

        for group in GROUPS:

            summary = summarize_results(pooled[horizon][group])

            summaries[(horizon, group)] = summary

            print(
                f"{name if group == 'strategy' else '':<10}"
                f"{labels[group]:<20}{summary['trades']:>9}"
                f"{summary['mean']:>+10.3f}"
                f"{summary['standard_error']:>8.3f}"
                f"{summary['win_rate']:>11.1%}"
            )

        print()

    print("'+/-' is one standard error. 'Went with' is the share of")
    print("samples where price moved in the signal's direction.")

    # ----------------------------------
    # What it says
    # ----------------------------------

    print("\n==========================================")
    print("WHAT THE CHECK SAYS")
    print("==========================================")

    for horizon, name in HORIZONS.items():

        strategy = summaries[(horizon, "strategy")]
        trend = summaries[(horizon, "trend")]

        if strategy["trades"] < 30:
            print(f"\n{name}: too few signals to judge.")
            continue

        print(f"\n{name}:")
        print(
            f"  Strategy 1.0 vs zero: "
            f"{describe_direction(z_score(strategy))} "
            f"({z_score(strategy):+.1f} standard errors)."
        )
        print(
            f"  Strategy 1.0 vs trend only: "
            f"{describe_difference(z_score(strategy, trend), 'trend only')} "
            f"({z_score(strategy, trend):+.1f})."
        )
        print(
            f"  Trend only vs zero: "
            f"{describe_direction(z_score(trend))} "
            f"({z_score(trend):+.1f})."
        )

    # ----------------------------------
    # Cost reference
    # ----------------------------------

    if spread_atr:

        typical = float(np.median(spread_atr))

        print("\n--- COST REFERENCE ---")
        print(
            f"A typical spread is about {typical:.2f} ATR. Paying it "
            f"on every trade means the average move has to be larger "
            f"than that just to break even."
        )

    # ----------------------------------
    # By session
    # ----------------------------------

    print("\n==========================================")
    print(
        f"BY SESSION ({HORIZONS[SESSION_HORIZON].upper()} AFTER THE SIGNAL)"
    )
    print("==========================================")
    print(
        "This slice was added after seeing earlier results, so treat "
        "it as a lead to check, not a finding."
    )

    sessions = sorted({
        label
        for group in GROUPS
        for label in pooled[SESSION_HORIZON]["sessions"][group]
    })

    print(
        f"\n{'Session':<18}{'Entry rule':<20}{'Samples':>9}"
        f"{'Avg move':>10}{'+/-':>8}"
    )

    for session in sessions:

        session_shown = False

        for group in GROUPS:

            moves = [
                move for move, label in zip(
                    pooled[SESSION_HORIZON][group],
                    pooled[SESSION_HORIZON]["sessions"][group]
                )
                if label == session
            ]

            if len(moves) < 30:
                continue

            summary = summarize_results(moves)

            print(
                f"{'' if session_shown else session:<18}"
                f"{labels[group]:<20}{summary['trades']:>9}"
                f"{summary['mean']:>+10.3f}"
                f"{summary['standard_error']:>8.3f}"
            )

            session_shown = True

        print()

    print("\n--- HOW TO READ THIS ---")
    print("- A real entry edge shows up as a clearly positive average")
    print("  move that is larger than the typical spread, and larger")
    print("  than the trend-only row.")
    print("- 'Trend only' above zero means following the trend helps")
    print("  by itself. The strategy then needs to beat that, not zero.")
    print("- Results on different pairs move together, so the real")
    print("  uncertainty is somewhat larger than the +/- shown.")

    print("\nSIGNAL QUALITY CHECK COMPLETED.")


if __name__ == "__main__":

    chosen_mode = sys.argv[1] if len(sys.argv) > 1 else "dev"

    if chosen_mode not in MODES:
        raise SystemExit(
            f"Unknown period '{chosen_mode}'. "
            f"Use one of: {', '.join(MODES)}."
        )

    try:
        run_signal_quality(chosen_mode)

    except Exception as error:

        print("\nSIGNAL QUALITY CHECK FAILED.")
        print(f"Reason: {error}")

        # Preserve the error details for troubleshooting.
        raise
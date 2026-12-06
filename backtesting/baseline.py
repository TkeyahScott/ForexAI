# ==========================================
# FOREXAI: RANDOM-ENTRY BASELINES
# ==========================================

# Answers one question: does Strategy 1.0's entry rule do any
# better than chance?
#
# A baseline enters trades at random, but everything else is
# identical to the real strategy: the same stop-loss and take-
# profit, spread filter, sessions, position sizing and costs.
# Only the decision to enter is replaced.
#
# Two baselines separate the two parts of the strategy:
#
#   RANDOM DIRECTION   Random time, random BUY or SELL.
#                      The "know nothing" baseline.
#
#   TREND ONLY         Random time, but only in the direction
#                      the H4 and H1 trend already point.
#                      Shows what the trend filter alone gives
#                      you, without the pullback entry.
#
# Comparing them shows what each part adds:
#   Trend filter value    = TREND ONLY - RANDOM DIRECTION
#   Pullback entry value  = STRATEGY   - TREND ONLY

import math

import numpy as np

from analysis.trade_analyzer import analyze_h4_trend, confirm_h1_trend


# ==========================================
# THE RANDOM SIGNAL SOURCES
# ==========================================

class RandomSignals:
    """
    Decides at random whether to enter on each candle.

    Plugs into run_symbol() as its signal_source.
    """

    def __init__(self, probability, seed, trend_only=False):
        """
        Args:
            probability: Chance of entering on a candle that is
                eligible (0.0 to 1.0).
            seed: Number that makes the random choices repeatable.
            trend_only: If True, only enter when the H4 and H1
                trends agree, in that direction.
        """

        self.probability = probability
        self.random = np.random.default_rng(seed)
        self.trend_only = trend_only

        # Candles this source was asked about, and how many of
        # them were eligible (trends agreed, for trend-only).
        self.seen = 0
        self.eligible = 0

    def __call__(self, h4_row, h1_row, m15_row):

        self.seen += 1

        if self.trend_only:

            h4_trend = analyze_h4_trend(h4_row)
            h1_trend = confirm_h1_trend(h1_row)

            if h4_trend != h1_trend or h4_trend == "NEUTRAL":
                return None

            direction = "BUY" if h4_trend == "BULLISH" else "SELL"

        else:

            direction = "BUY" if self.random.random() < 0.5 else "SELL"

            h4_trend = h1_trend = (
                "BULLISH" if direction == "BUY" else "BEARISH"
            )

        self.eligible += 1

        if self.random.random() >= self.probability:
            return None

        return {
            "h4_trend": h4_trend,
            "h1_trend": h1_trend,
            "entry_signal": direction
        }


def entry_probability(strategy_signals, eligible_candles):
    """
    The chance of entering on a candle that gives the baseline
    about as many entries as the real strategy had.
    """

    if eligible_candles <= 0:
        return 0.0

    return min(strategy_signals / eligible_candles, 1.0)


# ==========================================
# COMPARISON
# ==========================================

def summarize_results(r_values):
    """Average result and its uncertainty for a list of R results."""

    values = np.asarray(r_values, dtype=float)

    count = len(values)

    if count == 0:
        return {"trades": 0, "mean": 0.0, "standard_error": 0.0,
                "win_rate": 0.0}

    spread = values.std(ddof=1) if count > 1 else 0.0

    return {
        "trades": count,
        "mean": float(values.mean()),
        "standard_error": float(spread / math.sqrt(count)),
        "win_rate": float((values > 0).mean())
    }


def compare_to_baseline(strategy_r, baseline_runs):
    """
    Is the strategy's average result different from the
    baseline's, by more than chance would explain?

    Args:
        strategy_r: R results of the strategy's trades.
        baseline_runs: List with one list of R results per seed.

    Returns:
        dict with both averages, the difference, how many
        standard errors apart they are (z), and a plain verdict.
    """

    strategy = summarize_results(strategy_r)

    runs = [summarize_results(run) for run in baseline_runs if len(run)]

    if strategy["trades"] == 0 or not runs:
        return {"verdict": "Not enough trades to compare."}

    baseline_mean = float(np.mean([run["mean"] for run in runs]))

    # One run's uncertainty. Runs reuse the same price history, so
    # they are not independent and adding them up would overstate
    # how precise the baseline is.
    baseline_error = float(np.mean([run["standard_error"] for run in runs]))

    difference = strategy["mean"] - baseline_mean

    combined_error = math.sqrt(
        strategy["standard_error"] ** 2 + baseline_error ** 2
    )

    z = difference / combined_error if combined_error > 0 else 0.0

    if z <= -2:
        verdict = "WORSE than random entries"
    elif z >= 2:
        verdict = "BETTER than random entries"
    else:
        verdict = "NOT CLEARLY DIFFERENT from random entries"

    return {
        "strategy_mean": strategy["mean"],
        "strategy_error": strategy["standard_error"],
        "baseline_mean": baseline_mean,
        "baseline_error": baseline_error,
        "baseline_low": float(min(run["mean"] for run in runs)),
        "baseline_high": float(max(run["mean"] for run in runs)),
        "difference": difference,
        "z": z,
        "verdict": verdict
    }
    
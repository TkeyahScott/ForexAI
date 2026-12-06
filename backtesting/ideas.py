# ==========================================
# FOREXAI: CANDIDATE ENTRY IDEAS (STRATEGY 2)
# ==========================================

# Five entry ideas, written down BEFORE they were tested.
#
# Their settings are fixed here. If you change a number after
# seeing the screen's results, the screen can no longer be trusted,
# because you would be choosing the numbers that happened to work
# on this data. New ideas can be added, but every added idea makes
# the pass mark harder to reach honestly.
#
# Each idea only decides WHEN to enter and in WHICH direction.
# Stops, targets and costs are handled afterwards.
#
# Nothing here talks to MetaTrader 5.

from types import SimpleNamespace

import numpy as np
import pandas as pd

from analysis.trade_analyzer import (
    analyze_h4_trend,
    confirm_h1_trend,
    generate_m15_entry_signal
)
from backtesting.backtester import (
    align_indices,
    close_times_ns,
    eligible_mask,
    prepare_window,
    session_label
)


M15_MINUTES = 15


# ==========================================
# FIXED SETTINGS (DO NOT TUNE)
# ==========================================

# Idea 3: a breakout is a close beyond the highest high (or lowest
# low) of this many earlier M15 candles.
BREAKOUT_CANDLES = 20

# Idea 4: the London opening move must be at least this many ATR.
LONDON_DRIVE_MIN_ATR = 1.0

# Idea 5: the usual RSI levels. Not tuned.
RSI_OVERSOLD = 30
RSI_OVERBOUGHT = 70


# ==========================================
# THE MARKET, AS THE IDEAS SEE IT
# ==========================================

def direction_of(trend):
    """+1 for BULLISH, -1 for BEARISH, 0 for anything else."""

    if trend == "BULLISH":
        return 1

    if trend == "BEARISH":
        return -1

    return 0


def build_context(
    frames, spread_points, point, start_time=None, end_time=None
):
    """
    Gather everything the ideas need for one pair.

    Only candles where the evaluator could trade (market open,
    London or New York session running) become candidates, so every
    idea faces the same conditions as Strategy 1.0.

    Returns:
        A context object, or None if there is nothing to test.
    """

    window = prepare_window(frames, start_time, end_time)

    ready = window["ready"]

    if len(ready) == 0:
        return None

    m15 = frames["M15"]
    h1 = frames["H1"]
    h4 = frames["H4"]

    times = m15["time"]

    tradable = eligible_mask(times)

    candidates = [int(i) for i in ready if tradable[i]]

    if not candidates:
        return None

    h1_index = window["h1_index"]
    h4_index = window["h4_index"]

    # Trend direction on each candidate candle, using the analyzer's
    # own rules on the latest closed H4 and H1 candles.
    h4_dir = {}
    h1_dir = {}
    trend = {}
    labels = {}

    for i in candidates:

        k1 = int(h1_index[i])
        k4 = int(h4_index[i])

        h4_dir[i] = direction_of(analyze_h4_trend(h4.iloc[k4:k4 + 1]))
        h1_dir[i] = direction_of(confirm_h1_trend(h1.iloc[k1:k1 + 1]))

        # The trend counts only when H4 and H1 agree.
        trend[i] = h4_dir[i] if h4_dir[i] == h1_dir[i] else 0

        labels[i] = session_label(
            times.iloc[i] + pd.Timedelta(minutes=M15_MINUTES)
        )

    opens = m15["open"].to_numpy(dtype=float)
    highs = m15["high"].to_numpy(dtype=float)
    lows = m15["low"].to_numpy(dtype=float)
    closes = m15["close"].to_numpy(dtype=float)
    atr = m15["atr_14"].to_numpy(dtype=float)

    spread_prices = np.asarray(spread_points, dtype=float) * point

    with np.errstate(divide="ignore", invalid="ignore"):
        spread_atr = spread_prices / atr

    # Minute of the day in London at each candle's close.
    london = (times + pd.Timedelta(minutes=M15_MINUTES)).dt.tz_convert(
        "Europe/London"
    )

    london_minutes = (london.dt.hour * 60 + london.dt.minute).to_numpy()

    # Highest high and lowest low of the earlier candles
    # (not including the current one).
    prior_high = (
        pd.Series(highs).shift(1).rolling(BREAKOUT_CANDLES).max().to_numpy()
    )
    prior_low = (
        pd.Series(lows).shift(1).rolling(BREAKOUT_CANDLES).min().to_numpy()
    )

    # True where an H1 candle closed at the same moment as this M15 one.
    m15_close_ns = close_times_ns(m15, M15_MINUTES)
    h1_close_ns = close_times_ns(h1, 60)

    safe_h1 = np.clip(h1_index, 0, None)

    h1_just_closed = (h1_index >= 0) & (h1_close_ns[safe_h1] == m15_close_ns)

    return SimpleNamespace(
        frames=frames,
        candidates=candidates,
        h4_dir=h4_dir,
        h1_dir=h1_dir,
        trend=trend,
        labels=labels,
        opens=opens,
        highs=highs,
        lows=lows,
        closes=closes,
        atr=atr,
        rsi=m15["rsi_14"].to_numpy(dtype=float),
        spread_atr=spread_atr,
        london_minutes=london_minutes,
        prior_high=prior_high,
        prior_low=prior_low,
        h1_just_closed=h1_just_closed,
        h1_index=h1_index,
        h4_index=h4_index,
        time_ns=close_times_ns(m15, 0),
        limit=window["limit"]
    )


# ==========================================
# THE FIVE IDEAS
# ==========================================

# Each finder returns {candle index: direction}, where +1 means
# BUY and -1 means SELL.

def find_late_day_fade(ctx):
    """
    Idea 1: LATE-DAY TREND FADE.

    After London closes, while only New York is open, price has moved
    against the H4/H1 trend in past results. Enter AGAINST the trend
    on those candles. (This idea came from looking at earlier
    results, so it needs the strictest scrutiny.)
    """

    return {
        i: -ctx.trend[i]
        for i in ctx.candidates
        if ctx.labels[i] == "New York" and ctx.trend[i] != 0
    }


def find_h1_pullback(ctx):
    """
    Idea 2: H1 PULLBACK WITH THE H4 TREND.

    The same pullback-and-reclaim rule as Strategy 1.0, but applied
    to H1 candles in the direction of the H4 trend. Slower, with
    larger moves relative to costs.
    """

    found = {}

    h1 = ctx.frames["H1"]

    for i in ctx.candidates:

        if not ctx.h1_just_closed[i] or ctx.h4_dir[i] == 0:
            continue

        trend_text = "BULLISH" if ctx.h4_dir[i] == 1 else "BEARISH"

        k1 = int(ctx.h1_index[i])

        signal = generate_m15_entry_signal(
            h1.iloc[k1:k1 + 1], trend_text, trend_text
        )

        if signal == "BUY":
            found[i] = 1
        elif signal == "SELL":
            found[i] = -1

    return found


def find_breakout(ctx):
    """
    Idea 3: TREND BREAKOUT.

    In an agreed trend, enter when an M15 candle closes beyond the
    highest high (or lowest low) of the previous 20 candles.
    """

    found = {}

    for i in ctx.candidates:

        direction = ctx.trend[i]

        if direction == 1 and ctx.closes[i] > ctx.prior_high[i]:
            found[i] = 1

        elif direction == -1 and ctx.closes[i] < ctx.prior_low[i]:
            found[i] = -1

    return found


def find_london_drive(ctx):
    """
    Idea 4: LONDON OPEN DRIVE.

    At 09:00 London time, if price has moved at least one ATR since
    08:00, enter in the direction of that move.
    """

    found = {}

    for i in ctx.candidates:

        if ctx.london_minutes[i] != 9 * 60 or i < 3:
            continue

        move = ctx.closes[i] - ctx.opens[i - 3]

        if abs(move) >= LONDON_DRIVE_MIN_ATR * ctx.atr[i]:
            found[i] = 1 if move > 0 else -1

    return found


def find_rsi_extreme(ctx):
    """
    Idea 5: RSI EXTREME REVERSION.

    BUY when the M15 RSI falls below 30 and SELL when it rises
    above 70, betting on a bounce back.
    """

    found = {}

    for i in ctx.candidates:

        value = ctx.rsi[i]

        if value < RSI_OVERSOLD:
            found[i] = 1

        elif value > RSI_OVERBOUGHT:
            found[i] = -1

    return found


# The registered ideas, in the order they are reported.
IDEAS = [
    ("late_day_fade", "Late-day trend fade", find_late_day_fade),
    ("h1_pullback", "H1 pullback with H4 trend", find_h1_pullback),
    ("breakout", "Trend breakout (20 candles)", find_breakout),
    ("london_drive", "London open drive", find_london_drive),
    ("rsi_extreme", "RSI extreme reversion", find_rsi_extreme)
]
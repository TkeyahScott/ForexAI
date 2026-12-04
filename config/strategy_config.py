# ==========================================
# FOREXAI: STRATEGY CONFIGURATION
# ==========================================

# Every tunable number for Strategy 1.0 lives here.
# Change a value in this file instead of editing the
# evaluator, so every test and backtest uses the same settings.

from datetime import time


# ==========================================
# RISK AND REWARD
# ==========================================

# Stop-loss distance = ATR multiplier x M15 ATR14.
ATR_STOP_MULTIPLIER = 1.5

# Take-profit distance = stop distance x this ratio (1 risk : 2 reward).
RISK_REWARD_RATIO = 2.0

# Percentage of the account balance risked on each trade.
RISK_PERCENTAGE = 1.0


# ==========================================
# SPREAD FILTER
# ==========================================

# Reject the trade if the spread is larger than this
# share of the stop-loss distance (0.10 = 10%).
MAX_SPREAD_TO_STOP = 0.10


# ==========================================
# PRICE SANITY CHECK
# ==========================================

# Reject the trade if the live price is further than this many
# M15 ATRs from the last completed M15 close. A jump that large
# in one candle almost always means a bad quote or an extreme
# news spike. 0.0 turns the check off.
MAX_PRICE_JUMP_ATR = 2.0


# ==========================================
# DATA REQUIREMENTS
# ==========================================

# Candles to request from MT5 (more candles = settled EMAs).
CANDLES_TO_FETCH = 300

# Minimum candles each timeframe must have before analysis.
MIN_CANDLES = 150

# Length of each timeframe in minutes.
TIMEFRAME_MINUTES = {
    "M15": 15,
    "H1": 60,
    "H4": 240
}

# A healthy completed candle is between 1 and 2 candle-lengths
# old (measured from its open time). This extra grace is added
# on top before the data is called stale.
DATA_GRACE_MINUTES = 15


# ==========================================
# TREND STRENGTH (OPTIONAL)
# ==========================================

# Minimum H4 gap between EMA20 and EMA50, measured in H4 ATR.
# 0.0 turns the filter off, which keeps Strategy 1.0 exactly
# as written. Try 0.2 later to skip weak, flat trends.
MIN_TREND_GAP_ATR = 0.0


# ==========================================
# TRADING SESSIONS
# ==========================================

# Signals are only allowed while London or New York is open.
# Times are LOCAL to each city, so daylight saving is handled
# automatically. Format: (timezone, start, end).
SESSIONS = {
    "London": ("Europe/London", time(8, 0), time(16, 30)),
    "New York": ("America/New_York", time(8, 0), time(17, 0))
}


# ==========================================
# MARGIN SAFETY
# ==========================================

# The trade may use at most this fraction of the free margin.
MAX_MARGIN_USAGE = 0.5
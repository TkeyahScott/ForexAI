# ==========================================
# FOREXAI: BACKTEST CONFIGURATION
# ==========================================

# Settings for downloading history and running backtests.
# Strategy settings (ATR stop, spread limit, sessions and so on)
# stay in strategy_config.py, so the backtest always uses the
# same rules as the live evaluator.


# ==========================================
# PAIRS
# ==========================================

SYMBOLS = [
    "EURUSD",
    "USDJPY",
    "GBPUSD",
    "EURJPY",
    "GBPJPY",
    "AUDUSD",
    "USDCAD",
    "USDCHF"
]


# ==========================================
# HISTORY DOWNLOAD
# ==========================================

# How many years of history to try to download.
# MT5 may have less. The download report shows what it found.
HISTORY_YEARS = 2

# Extra days downloaded before the test period so the
# indicators have time to settle. About 33 days of H4 candles
# are used up as warm-up.
EXTRA_HISTORY_DAYS = 45

# Candles requested from MT5 per timeframe (more than enough
# for two years, so MT5 returns as much as it has).
BARS_REQUESTED = {
    "M15": 70000,
    "H1": 20000,
    "H4": 6000
}

# Where downloaded history and backtest results are saved.
HISTORY_FOLDER = "backtesting/history"
RESULTS_FOLDER = "backtesting/results"


# ==========================================
# BACKTEST RULES
# ==========================================

# Each trade risks RISK_PERCENTAGE (from strategy_config) of
# this balance. It stays fixed, so results are not inflated
# by compounding.
START_BALANCE = 3000.0

# Commission charged per lot for a full round trip
# (open and close), in account currency. 0.0 means none.
# Set this to match your real account type.
COMMISSION_PER_LOT = 0.0

# Candles of each timeframe the evaluator is shown. The first
# trade can only happen once this many candles exist.
WARMUP_CANDLES = 200


# ==========================================
# LOCKED-AWAY TEST PERIOD (HOLDOUT)
# ==========================================

# Everything from this date onward is the HOLDOUT. It is kept
# locked away while you try ideas, and only checked at the end.
# Everything before it is the DEVELOPMENT period, where ideas
# can be tried freely.
#
# Do not move this date after you have looked at results.
# Moving it would let you peek at data you meant to hide.
HOLDOUT_START = "2026-06-08"

# Every time the holdout is opened, a line is added to this file.
HOLDOUT_LOG = "backtesting/results/holdout_access.log"


# ==========================================
# RANDOM-ENTRY BASELINE
# ==========================================

# Each number is a different random draw. More seeds give a
# steadier baseline but take longer to run.
BASELINE_SEEDS = [1, 2, 3]


# ==========================================
# SPEED
# ==========================================

# Indicators for each pair are calculated once and saved here.
# Delete this folder if you change the indicator code.
PROCESSED_CACHE_FOLDER = "backtesting/history/processed"

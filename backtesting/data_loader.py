# ==========================================
# FOREXAI: BACKTEST DATA LOADER
# ==========================================

# Loads saved history for one pair and adds the technical
# indicators. The indicator calculation is the slowest part of a
# backtest, so the result is saved and reused until the history
# files change.
#
# If you change the indicator code, delete the cache folder
# (PROCESSED_CACHE_FOLDER in backtest_config.py) to rebuild it.

from pathlib import Path

import pandas as pd

from analysis.indicator_pipeline import process_market_data
from backtesting.history_store import history_path, load_history
from config import backtest_config as bcfg


TIMEFRAMES = ("M15", "H1", "H4")


def _cache_path(symbol):
    return Path(bcfg.PROCESSED_CACHE_FOLDER) / f"{symbol}.pkl"


def _cache_is_current(cache, symbol):
    """True if the cache is newer than all three history files."""

    if not cache.exists():
        return False

    newest_history = max(
        history_path(symbol, timeframe).stat().st_mtime
        for timeframe in TIMEFRAMES
    )

    return cache.stat().st_mtime >= newest_history


def load_processed(symbol, log=print):
    """
    Load one pair's history with indicators added.

    Returns:
        (frames, spread_points) where frames is a dict of
        "M15", "H1" and "H4" DataFrames, or None if the history
        has not been downloaded.

    Raises an error if the indicator calculation fails.
    """

    raw = {timeframe: load_history(symbol, timeframe)
           for timeframe in TIMEFRAMES}

    if any(frame is None for frame in raw.values()):
        return None

    cache = _cache_path(symbol)

    if _cache_is_current(cache, symbol):

        frames = pd.read_pickle(cache)

    else:

        log("  Calculating indicators (saved for next time)...")

        processed = process_market_data({symbol: raw})[symbol]

        if not isinstance(processed, dict) or any(
            processed.get(timeframe) is None for timeframe in TIMEFRAMES
        ):
            raise RuntimeError("Indicator calculation returned no data.")

        frames = {timeframe: processed[timeframe]
                  for timeframe in TIMEFRAMES}

        cache.parent.mkdir(parents=True, exist_ok=True)

        pd.to_pickle(frames, cache)

    if len(frames["M15"]) != len(raw["M15"]):
        raise RuntimeError(
            "Saved indicators do not match the history. "
            "Delete the cache folder and try again."
        )

    return frames, raw["M15"]["spread"].to_numpy()
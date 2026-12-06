# ==========================================
# FOREXAI: BACKTEST HISTORY STORE
# ==========================================

# Saves downloaded MT5 history to CSV files and loads it back,
# so backtests run offline and give the same answer every time.
#
# Nothing in this file talks to MetaTrader 5.

import json
from pathlib import Path

import pandas as pd

from config import backtest_config as bcfg


# Columns kept from MT5's candle data.
CANDLE_COLUMNS = [
    "time",
    "open",
    "high",
    "low",
    "close",
    "tick_volume",
    "spread",
    "real_volume"
]


# ==========================================
# FILE LOCATIONS
# ==========================================

def _history_folder():
    """The history folder, created if it does not exist."""

    folder = Path(bcfg.HISTORY_FOLDER)
    folder.mkdir(parents=True, exist_ok=True)

    return folder


def history_path(symbol, timeframe):
    """File path for one pair and timeframe."""

    return _history_folder() / f"{symbol}_{timeframe}.csv"


def specs_path():
    """File path for the saved symbol specifications."""

    return _history_folder() / "symbol_specs.json"


# ==========================================
# CANDLE HISTORY
# ==========================================

def save_history(dataframe, symbol, timeframe):
    """Save one pair's candles for one timeframe."""

    dataframe.to_csv(history_path(symbol, timeframe), index=False)


def load_history(symbol, timeframe):
    """
    Load saved candles.

    Returns None if nothing has been downloaded yet.
    """

    path = history_path(symbol, timeframe)

    if not path.exists():
        return None

    dataframe = pd.read_csv(path)

    dataframe["time"] = pd.to_datetime(dataframe["time"], utc=True)

    return dataframe


def rates_to_frame(rates, convert_timestamps, cutoff):
    """
    Turn raw MT5 rates into a clean candle DataFrame.

    Args:
        rates: The array MT5 returned.
        convert_timestamps: Function that converts MT5 timestamps
            to UTC (the same one the live data code uses).
        cutoff: Candles older than this UTC time are dropped.

    Returns:
        A DataFrame sorted oldest to newest, with no duplicates.
    """

    dataframe = pd.DataFrame(rates)

    dataframe["time"] = convert_timestamps(dataframe["time"])

    dataframe = dataframe[CANDLE_COLUMNS]

    dataframe = dataframe[dataframe["time"] >= cutoff]

    dataframe = dataframe.drop_duplicates(subset=["time"])

    return dataframe.sort_values("time").reset_index(drop=True)


# ==========================================
# SYMBOL SPECIFICATIONS
# ==========================================

def save_specs(specs):
    """Save symbol specifications (tick values, lot sizes, etc.)."""

    with open(specs_path(), "w", encoding="utf-8") as file:
        json.dump(specs, file, indent=2)


def load_specs():
    """Load saved symbol specifications, or an empty dict."""

    path = specs_path()

    if not path.exists():
        return {}

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


# ==========================================
# TIMESTAMP CHECK
# ==========================================

def weekly_open_hours(h1_dataframe):
    """
    Check that candle timestamps convert to UTC correctly.

    The forex week opens at 5pm New York time all year round.
    So the first candle after each weekend should read 17 in
    New York time. If your broker's clock changes on different
    dates than the code assumes, a few weeks per year will read
    16 or 18 instead.

    Returns:
        dict of {New York hour: number of weekends}.
    """

    times = h1_dataframe["time"]

    # A gap of more than 40 hours is a weekend.
    weekend_gaps = times.diff() > pd.Timedelta(hours=40)

    first_candles = times[weekend_gaps]

    hours = first_candles.dt.tz_convert("America/New_York").dt.hour

    return {
        int(hour): int(count)
        for hour, count in hours.value_counts().sort_index().items()
    }
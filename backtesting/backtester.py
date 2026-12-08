# ==========================================
# FOREXAI: BACKTESTER
# ==========================================

# Replays history one M15 candle at a time through the SAME
# evaluator the live system uses, then follows each approved
# trade forward to see whether the stop-loss or take-profit
# was hit first.
#
# Rules that keep the replay honest:
#
# - At each M15 candle, the evaluator only sees H1 and H4 candles
#   that had already CLOSED at that moment (no future data).
# - BUY trades enter at the ask and SELL trades at the bid, using
#   the spread recorded on that candle.
# - BUY trades exit at the bid and SELL trades exit at the ask.
# - If one candle touches both the stop-loss and the take-profit,
#   the stop-loss is assumed to have been hit first.
# - If a candle opens beyond the stop-loss (a gap), the trade
#   exits at that worse opening price.
# - Only one trade per pair is open at a time.
#
# Not modelled: swap (overnight fees), slippage, margin, and
# limits on trades across correlated pairs.

from collections import Counter
from contextlib import nullcontext
from unittest import mock

import numpy as np
import pandas as pd

from analysis.trade_analyzer import analyze_market
from config import backtest_config as bcfg
from config import strategy_config as cfg
from trading_engine import trade_evaluator
from trading_engine.trade_evaluator import evaluate_trade


M15_MINUTES = cfg.TIMEFRAME_MINUTES["M15"]
H1_MINUTES = cfg.TIMEFRAME_MINUTES["H1"]
H4_MINUTES = cfg.TIMEFRAME_MINUTES["H4"]

NANOSECONDS_PER_MINUTE = 60 * 1_000_000_000


# ==========================================
# TIME ALIGNMENT (NO LOOK-AHEAD)
# ==========================================

def close_times_ns(dataframe, minutes):
    """
    Closing time of every candle as integer nanoseconds.

    MT5 timestamps are candle OPEN times, so the close is the
    open time plus the candle length.
    """

    times = dataframe["time"].dt.tz_convert("UTC").dt.tz_localize(None)

    open_ns = times.to_numpy().astype("datetime64[ns]").astype("int64")

    return open_ns + minutes * NANOSECONDS_PER_MINUTE


def align_indices(m15_close_ns, higher_close_ns):
    """
    For every M15 candle, find the newest higher-timeframe candle
    that had already CLOSED by the time the M15 candle closed.

    Returns -1 where no higher-timeframe candle had closed yet.
    """

    return (
        np.searchsorted(higher_close_ns, m15_close_ns, side="right") - 1
    )


# ==========================================
# TRADE SIMULATION
# ==========================================

def simulate_trade(
    direction,
    entry_price,
    stop_loss,
    take_profit,
    opens,
    highs,
    lows,
    closes,
    spreads
):
    """
    Follow one trade forward, candle by candle.

    The candle arrays start with the candle AFTER the signal.
    Candle prices are BID prices. Spreads are in price units.

    Returns:
        (candle offset, exit price, exit reason) where the reason
        is TP, SL or END (data ran out), or None if there are no
        candles to follow.
    """

    count = len(opens)

    if count == 0:
        return None

    for k in range(count):

        open_price = opens[k]
        high_price = highs[k]
        low_price = lows[k]
        spread = spreads[k]

        if direction == "BUY":

            # BUY trades close at the bid.
            if open_price <= stop_loss:
                return k, float(open_price), "SL"

            if low_price <= stop_loss:
                return k, float(stop_loss), "SL"

            if high_price >= take_profit:
                return k, float(take_profit), "TP"

        else:

            # SELL trades close at the ask (bid plus spread).
            if open_price + spread >= stop_loss:
                return k, float(open_price + spread), "SL"

            if high_price + spread >= stop_loss:
                return k, float(stop_loss), "SL"

            if low_price + spread <= take_profit:
                return k, float(take_profit), "TP"

    # The data ended while the trade was still open.
    last = count - 1

    if direction == "BUY":
        return last, float(closes[last]), "END"

    return last, float(closes[last] + spreads[last]), "END"


def r_multiple(direction, entry_price, stop_loss, exit_price):
    """
    Trade result in units of risk.

    +2.0 means the trade made twice what it risked.
    -1.0 means the stop-loss was hit.
    """

    if direction == "BUY":
        return (exit_price - entry_price) / (entry_price - stop_loss)

    return (entry_price - exit_price) / (stop_loss - entry_price)


def session_label(close_time):
    """Which sessions were open: London, New York, or both."""

    names = []

    for name, (zone, start, end) in cfg.SESSIONS.items():

        local_time = close_time.tz_convert(zone).time()

        if start <= local_time < end:
            names.append(name)

    return "+".join(names) if names else "None"


# ==========================================
# WHICH CANDLES CAN BE TRADED
# ==========================================

def eligible_mask(m15_times):
    """
    True for every M15 candle where the market is open and a
    London or New York session is running.

    The evaluator rejects every other candle for those two
    reasons, so skipping them here saves time without changing
    any result. A test checks this matches the evaluator exactly.
    """

    close_time = m15_times + pd.Timedelta(minutes=M15_MINUTES)

    # The evaluator runs two minutes after each candle closes.
    now = (close_time + pd.Timedelta(minutes=2)).dt.tz_convert("UTC")

    weekday = now.dt.dayofweek.to_numpy()
    hour = now.dt.hour.to_numpy()

    # The weekly closure: Friday 22:00 to Sunday 22:00 UTC.
    closed = (
        (weekday == 5)
        | ((weekday == 4) & (hour >= 22))
        | ((weekday == 6) & (hour < 22))
    )

    in_session = np.zeros(len(m15_times), dtype=bool)

    for zone, start, end in cfg.SESSIONS.values():

        local = close_time.dt.tz_convert(zone)

        minutes = (local.dt.hour * 60 + local.dt.minute).to_numpy()

        in_session |= (
            (minutes >= start.hour * 60 + start.minute)
            & (minutes < end.hour * 60 + end.minute)
        )

    return (~closed) & in_session


def _timestamp_ns(timestamp):
    """A timestamp as integer nanoseconds (UTC)."""

    value = pd.Timestamp(timestamp).tz_convert("UTC").tz_localize(None)

    return int(value.to_datetime64().astype("datetime64[ns]").astype("int64"))


# ==========================================
# WHICH CANDLES ARE TESTED
# ==========================================

def prepare_window(frames, start_time=None, end_time=None):
    """
    Work out which M15 candles can be tested and which higher-
    timeframe candles each one is allowed to see.

    A candle can be tested once every timeframe has enough history
    and there is at least one later candle inside the window.

    Returns:
        dict with h1_index and h4_index (newest closed candle for
        each M15 candle), ready (candles that can be tested) and
        limit (first candle outside the window).
    """

    warmup = bcfg.WARMUP_CANDLES

    m15 = frames["M15"]

    count = len(m15)

    m15_close_ns = close_times_ns(m15, M15_MINUTES)
    m15_open_ns = close_times_ns(m15, 0)

    h1_index = align_indices(
        m15_close_ns, close_times_ns(frames["H1"], H1_MINUTES)
    )
    h4_index = align_indices(
        m15_close_ns, close_times_ns(frames["H4"], H4_MINUTES)
    )

    # The window being tested: candles [first_allowed, limit).
    first_allowed = 0
    limit = count

    if start_time is not None:
        first_allowed = int(np.searchsorted(
            m15_open_ns, _timestamp_ns(start_time), side="left"
        ))

    if end_time is not None:
        limit = int(np.searchsorted(
            m15_open_ns, _timestamp_ns(end_time), side="left"
        ))

    indexes = np.arange(count)

    ready = np.where(
        (indexes >= warmup - 1)
        & (h1_index >= warmup - 1)
        & (h4_index >= warmup - 1)
        & (indexes >= first_allowed)
        & (indexes < limit - 1)
    )[0]

    return {
        "h1_index": h1_index,
        "h4_index": h4_index,
        "ready": ready,
        "limit": limit
    }


# ==========================================
# REPLAY ONE PAIR
# ==========================================

def run_symbol(
    symbol,
    frames,
    spread_points,
    broker,
    point,
    start_time=None,
    end_time=None,
    signal_source=None
):
    """
    Replay one pair through the evaluator.

    Args:
        symbol: Pair name, e.g. "EURUSD".
        frames: Dict of full-history DataFrames with indicators:
            "M15", "H1" and "H4".
        spread_points: Array with the recorded spread (in points)
            for every M15 candle.
        broker: BacktestBroker.
        point: Price size of one point for this pair.
        start_time: Only trade from this UTC time onward.
        end_time: Only trade before this UTC time. Trades still
            open then are closed at the last candle before it, so
            no later prices leak into the result.
        signal_source: Optional function that replaces Strategy
            1.0's entry signal (used by the random baseline). It
            receives the latest H4, H1 and M15 rows and returns an
            analysis dict, or None for "no trade". Every other
            evaluator check still runs.

    Returns:
        dict with trades, signal counts, rejection reasons and the
        period tested.
    """

    warmup = bcfg.WARMUP_CANDLES

    m15 = frames["M15"]
    h1 = frames["H1"]
    h4 = frames["H4"]

    if len(spread_points) != len(m15):
        raise ValueError("Spread data does not match the M15 candles.")

    count = len(m15)

    window = prepare_window(frames, start_time, end_time)

    h1_index = window["h1_index"]
    h4_index = window["h4_index"]
    ready = window["ready"]
    limit = window["limit"]

    opens = m15["open"].to_numpy(dtype=float)
    highs = m15["high"].to_numpy(dtype=float)
    lows = m15["low"].to_numpy(dtype=float)
    closes = m15["close"].to_numpy(dtype=float)

    spread_prices = np.asarray(spread_points, dtype=float) * point

    m15_times = m15["time"]

    result = {
        "symbol": symbol,
        "trades": [],
        "signals": 0,
        "candidates": 0,
        "eligible_bars": 0,
        "rejections": Counter(),
        "tested_from": None,
        "tested_to": None
    }

    if len(ready) == 0:
        return result

    tradable = eligible_mask(m15_times)

    result["eligible_bars"] = int(tradable[ready].sum())
    result["tested_from"] = m15_times.iloc[int(ready[0])]
    result["tested_to"] = m15_times.iloc[limit - 1]

    # When a custom signal source is used, the evaluator is told to
    # accept its analysis instead of running Strategy 1.0. All of the
    # evaluator's other checks still run.
    chosen = {}

    def chosen_analysis(h4_data, h1_data, m15_data):
        return chosen["analysis"]

    if signal_source is None:
        patch_context = nullcontext()
    else:
        patch_context = mock.patch.object(
            trade_evaluator, "analyze_market", chosen_analysis
        )

    busy_until = -1

    with patch_context:

        for i in range(int(ready[0]), int(ready[-1]) + 1):

            # Only one trade per pair at a time.
            if i <= busy_until:
                continue

            # Skip candles the evaluator would reject because the
            # market is closed or no session is open.
            if not tradable[i]:
                continue

            result["candidates"] += 1

            k1 = int(h1_index[i])
            k4 = int(h4_index[i])

            h4_row = h4.iloc[k4:k4 + 1]
            h1_row = h1.iloc[k1:k1 + 1]
            m15_row = m15.iloc[i:i + 1]

            # Quick check using only the latest candle of each
            # timeframe. The analyzer only reads the latest candle, so
            # this gives the same answer as the full evaluation.
            if signal_source is None:
                analysis = analyze_market(h4_row, h1_row, m15_row)
            else:
                analysis = signal_source(h4_row, h1_row, m15_row)

            if analysis is None:
                continue

            if analysis["entry_signal"] not in ("BUY", "SELL"):
                continue

            chosen["analysis"] = analysis

            result["signals"] += 1

            close_time = (
                m15_times.iloc[i] + pd.Timedelta(minutes=M15_MINUTES)
            )

            # The evaluator runs shortly after each candle closes.
            now = close_time + pd.Timedelta(minutes=2)

            # Full evaluation with the candles available now.
            slices = {
                "H4": h4.iloc[k4 - warmup + 1:k4 + 1],
                "H1": h1.iloc[k1 - warmup + 1:k1 + 1],
                "M15": m15.iloc[i - warmup + 1:i + 1]
            }

            broker.set_bar(closes[i], spread_points[i])

            evaluation = evaluate_trade(symbol, slices, broker, now)

            if evaluation["decision"] not in ("BUY", "SELL"):
                result["rejections"][evaluation["reasons"][0]] += 1
                continue

            plan = evaluation["plan"]
            sizing = evaluation["sizing"]
            direction = evaluation["decision"]

            outcome = simulate_trade(
                direction,
                plan["entry_price"],
                plan["stop_loss"],
                plan["take_profit"],
                opens[i + 1:limit],
                highs[i + 1:limit],
                lows[i + 1:limit],
                closes[i + 1:limit],
                spread_prices[i + 1:limit]
            )

            if outcome is None:
                continue

            offset, exit_price, exit_reason = outcome

            exit_index = i + 1 + offset

            exit_time = (
                m15_times.iloc[exit_index]
                + pd.Timedelta(minutes=M15_MINUTES)
            )

            result_r = r_multiple(
                direction,
                plan["entry_price"],
                plan["stop_loss"],
                exit_price
            )

            # Money result: 1R equals the money lost at the stop-loss.
            risk_money = sizing["projected_trade_loss"]

            commission = bcfg.COMMISSION_PER_LOT * sizing["position_size"]

            result["trades"].append({
                "symbol": symbol,
                "direction": direction,
                "signal_time": close_time,
                "exit_time": exit_time,
                "session": session_label(close_time),
                "entry_price": plan["entry_price"],
                "stop_loss": plan["stop_loss"],
                "take_profit": plan["take_profit"],
                "exit_price": exit_price,
                "exit_reason": exit_reason,
                "volume": sizing["position_size"],
                "risk_money": risk_money,
                "r_multiple": result_r,
                "pnl_money": result_r * risk_money - commission,
                "spread_to_stop": plan["spread_to_stop"],
                "hours_held": (
                    (exit_time - close_time).total_seconds() / 3600
                )
            })

            busy_until = exit_index

    return result


# ==========================================
# STATISTICS
# ==========================================

def build_equity_curve(trades, start_balance):
    """
    Account balance after each trade closes, oldest first.

    Returns a DataFrame with exit_time, pnl_money and equity.
    """

    ordered = sorted(trades, key=lambda trade: trade["exit_time"])

    curve = pd.DataFrame({
        "exit_time": [trade["exit_time"] for trade in ordered],
        "pnl_money": [trade["pnl_money"] for trade in ordered]
    })

    curve["equity"] = start_balance + curve["pnl_money"].cumsum()

    return curve


def compute_statistics(trades, start_balance):
    """
    Summary numbers for a list of trades.

    Returns a dict, or {"trades": 0} when there are no trades.
    """

    if not trades:
        return {"trades": 0}

    ordered = sorted(trades, key=lambda trade: trade["exit_time"])

    r_values = np.array([t["r_multiple"] for t in ordered])
    pnl = np.array([t["pnl_money"] for t in ordered])

    wins = r_values > 0
    losses = r_values < 0

    gross_profit = pnl[pnl > 0].sum()
    gross_loss = -pnl[pnl < 0].sum()

    profit_factor = (
        gross_profit / gross_loss if gross_loss > 0 else float("inf")
    )

    # Largest drop from a peak in the account balance.
    equity = start_balance + np.cumsum(pnl)
    peaks = np.maximum.accumulate(np.concatenate([[start_balance], equity]))[1:]
    drawdown = peaks - equity

    # Longest run of losing trades.
    longest = current = 0

    for is_loss in losses:
        current = current + 1 if is_loss else 0
        longest = max(longest, current)

    return {
        "trades": len(ordered),
        "wins": int(wins.sum()),
        "losses": int(losses.sum()),
        "win_rate": float(wins.mean()),
        "average_win_r": float(r_values[wins].mean()) if wins.any() else 0.0,
        "average_loss_r": float(r_values[losses].mean()) if losses.any() else 0.0,
        "expectancy_r": float(r_values.mean()),
        "total_r": float(r_values.sum()),
        "profit_factor": float(profit_factor),
        "net_profit": float(pnl.sum()),
        "return_percent": float(pnl.sum() / start_balance * 100),
        "max_drawdown": float(drawdown.max()),
        "max_drawdown_percent": float((drawdown / peaks).max() * 100),
        "longest_losing_streak": int(longest),
        "average_hours_held": float(
            np.mean([t["hours_held"] for t in ordered])
        )
    }


def group_statistics(trades, key):
    """
    Statistics for each value of a trade field, for example
    per pair ("symbol") or per session ("session").

    Returns:
        dict of {value: statistics}.
    """

    groups = {}

    for trade in trades:
        groups.setdefault(trade[key], []).append(trade)

    return {
        value: compute_statistics(group, bcfg.START_BALANCE)
        for value, group in sorted(groups.items())
    }


def max_concurrent_trades(trades):
    """
    The most trades open at the same moment across all pairs.

    A high number means many trades overlapped, which matters
    because pairs like EURUSD and GBPUSD often move together.
    """

    events = []

    for trade in trades:
        events.append((trade["signal_time"], 1))
        events.append((trade["exit_time"], -1))

    # At the same moment, closings are counted before openings.
    events.sort(key=lambda event: (event[0], event[1]))

    open_now = most = 0

    for _, change in events:
        open_now += change
        most = max(most, open_now)

    return most
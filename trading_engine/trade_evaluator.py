# ==========================================
# FOREXAI: TRADE EVALUATOR
# ==========================================

# Takes the processed market data for one currency pair
# and decides: BUY, SELL or NO TRADE.
#
# Every NO TRADE includes a reason code, so you can always
# see WHY a trade was rejected.
#
# This module is READ-ONLY. It never places trades.
#
# Checks run in this order. The first problem stops the
# evaluation and becomes the NO TRADE reason:
#
#   1. Data is present, clean and has enough candles.
#   2. H4, H1 and M15 data line up in time.
#   3. The forex market is open and the data is fresh.
#   4. London or New York is open (session filter).
#   5. The H4 trend is strong enough (optional filter).
#   6. Strategy 1.0 says BUY or SELL.
#   7. The live price is close to the last candle (price sanity).
#   8. Entry, stop-loss and take-profit are calculated.
#   9. The spread is no more than 10% of the stop-loss.
#  10. The stop-loss respects the broker's minimum distance.
#  11. The position size fits the risk limit.
#  12. The account has enough free margin.

import math
import time as time_module

import pandas as pd

from config import strategy_config as cfg
from data.data_validator import validate_market_data
from analysis.trade_analyzer import analyze_market
from risk_management.risk_calculator import (
    calculate_stop_loss_take_profit
)


# ==========================================
# REASON CODES
# ==========================================

REASON_TEXT = {
    "DATA_UNAVAILABLE": "Market data or a live price is missing.",
    "BAD_DATA": "Market data failed validation.",
    "INSUFFICIENT_DATA": "Not enough candles for reliable indicators.",
    "MISALIGNED_DATA": "Timeframes do not line up in time.",
    "MARKET_CLOSED": "The forex market is closed.",
    "STALE_DATA": "Market data is too old.",
    "OUTSIDE_SESSION": "Outside London and New York trading hours.",
    "TREND_TOO_WEAK": "H4 trend is too weak.",
    "H4_NEUTRAL": "H4 trend is neutral.",
    "H1_NEUTRAL": "H1 does not confirm a direction.",
    "HTF_DISAGREE": "H4 and H1 point in opposite directions.",
    "NO_ENTRY_PATTERN": "No M15 pullback entry on the latest candle.",
    "PRICE_JUMP": "Live price is too far from the last candle close.",
    "SPREAD_TOO_WIDE": "Spread is too large compared to the stop-loss.",
    "STOP_TOO_CLOSE": "Stop-loss or target is closer than the broker allows.",
    "RISK_LIMIT": "Position would exceed the permitted risk.",
    "BELOW_MIN_VOLUME": "Risk limit allows less than the broker's minimum lot.",
    "SIZING_ERROR": "Position size could not be calculated.",
    "INSUFFICIENT_MARGIN": "Not enough free margin for this trade."
}


# ==========================================
# SMALL HELPERS
# ==========================================

def _no_trade(symbol, reason, detail=None, **extra):
    """Build a NO TRADE result with one reason code."""

    result = {
        "symbol": symbol,
        "decision": "NO TRADE",
        "reasons": [reason],
        "message": detail or REASON_TEXT.get(reason, reason),
        "plan": None,
        "sizing": None
    }

    result.update(extra)

    return result


def _as_utc(value):
    """Convert a timestamp into a UTC-aware Pandas Timestamp."""

    timestamp = pd.Timestamp(value)

    if timestamp.tzinfo is None:
        return timestamp.tz_localize("UTC")

    return timestamp.tz_convert("UTC")


def _candle_close(dataframe, timeframe):
    """Closing time of the latest candle (open time + length)."""

    open_time = _as_utc(dataframe["time"].iloc[-1])

    return open_time + pd.Timedelta(
        minutes=cfg.TIMEFRAME_MINUTES[timeframe]
    )


def _is_finite_number(value):
    """True only for real, finite numbers."""

    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _market_closed(now):
    """
    Approximate the weekly forex closure in UTC:
    Friday 22:00 until Sunday 22:00.
    """

    weekday = now.weekday()

    if weekday == 5:
        return True

    if weekday == 4 and now.hour >= 22:
        return True

    if weekday == 6 and now.hour < 22:
        return True

    return False


def _in_session(close_time):
    """True if London or New York is open at this moment."""

    for timezone_name, start, end in cfg.SESSIONS.values():

        local_time = close_time.tz_convert(timezone_name).time()

        if start <= local_time < end:
            return True

    return False


def _round_conservative(price, digits, direction):
    """
    Round a stop-loss or take-profit to the symbol's price
    precision in the SAFER direction: risk is never understated
    and reward is never overstated.

    BUY levels round down. SELL levels round up.
    """

    factor = 10 ** digits

    # The inner round() removes floating-point noise
    # such as 110409.99999999999.
    scaled = round(price * factor, 6)

    if direction == "BUY":
        return math.floor(scaled) / factor

    return math.ceil(scaled) / factor


def _check_dataset(dataframe, timeframe, indicator_columns):
    """
    Check one timeframe's data.

    Returns None if the data is fine, otherwise a tuple
    of (reason code, message).
    """

    if not isinstance(dataframe, pd.DataFrame) or dataframe.empty:
        return ("DATA_UNAVAILABLE", f"{timeframe} data is missing.")

    price_columns = ["time", "open", "high", "low", "close"]

    missing = [
        column for column in price_columns + indicator_columns
        if column not in dataframe.columns
    ]

    if missing:
        return (
            "BAD_DATA",
            f"{timeframe} data is missing columns: {', '.join(missing)}."
        )

    if len(dataframe) < cfg.MIN_CANDLES:
        return (
            "INSUFFICIENT_DATA",
            f"{timeframe} has {len(dataframe)} candles; "
            f"{cfg.MIN_CANDLES} are required."
        )

    # The validator rejects missing values in any non-price column,
    # and indicators legitimately start as NaN. So only the raw
    # candle columns go through it.
    validation = validate_market_data(dataframe[price_columns])

    if not validation["valid"]:
        return (
            "BAD_DATA",
            f"{timeframe} data failed validation: "
            f"{'; '.join(validation['errors'])}"
        )

    # The latest candle must have usable indicator values.
    latest = dataframe.iloc[-1]

    for column in indicator_columns:
        if not _is_finite_number(latest[column]):
            return (
                "BAD_DATA",
                f"{timeframe} latest {column} is not a valid number."
            )

    return None


# ==========================================
# DATA AND TIMING CHECKS
# ==========================================

def check_data_and_timing(symbol, symbol_data, now, check_session=True):
    """
    Steps 1 to 4: is the market data usable right now?

    Checks that the data is present and clean, that the timeframes
    line up, that the market is open, that the data is fresh and,
    optionally, that London or New York is open.

    Args:
        symbol: The broker's symbol name.
        symbol_data: Dict with processed "H4", "H1" and "M15" frames.
        now: Current UTC time (None uses the real clock).
        check_session: False to skip the session check, so a person
            choosing a trade by hand can be warned instead of blocked.

    Returns:
        None if the data is fine, otherwise a NO TRADE result.
    """

    if now is None:
        now = pd.Timestamp.now(tz="UTC")
    else:
        now = _as_utc(now)

    # --------------------------------------
    # STEP 1: Data present, clean, long enough
    # --------------------------------------

    if not isinstance(symbol_data, dict):
        return _no_trade(
            symbol,
            "DATA_UNAVAILABLE",
            "No market data for this symbol."
        )

    h4_columns = ["close", "ema_20", "ema_50"]

    # Only needed when the optional trend-strength filter is on.
    if cfg.MIN_TREND_GAP_ATR > 0:
        h4_columns.append("atr_14")

    required_indicators = {
        "H4": h4_columns,
        "H1": ["ema_20", "ema_50", "rsi_14"],
        "M15": ["ema_20", "rsi_14", "atr_14"]
    }

    for timeframe in ("H4", "H1", "M15"):

        problem = _check_dataset(
            symbol_data.get(timeframe),
            timeframe,
            required_indicators[timeframe]
        )

        if problem:
            return _no_trade(symbol, problem[0], problem[1])

    h4_data = symbol_data["H4"]
    h1_data = symbol_data["H1"]
    m15_data = symbol_data["M15"]

    # --------------------------------------
    # STEP 2: Timeframes line up in time
    # --------------------------------------

    # H4 and H1 candles must have closed no later than the
    # latest M15 candle. Otherwise one frame is ahead of another.
    m15_close = _candle_close(m15_data, "M15")

    for timeframe in ("H4", "H1"):

        if _candle_close(symbol_data[timeframe], timeframe) > m15_close:
            return _no_trade(
                symbol,
                "MISALIGNED_DATA",
                f"Latest {timeframe} candle closes after the latest "
                f"M15 candle."
            )

    # --------------------------------------
    # STEP 3: Market open and data fresh
    # --------------------------------------

    if _market_closed(now):
        return _no_trade(symbol, "MARKET_CLOSED")

    for timeframe in ("H4", "H1", "M15"):

        open_time = _as_utc(symbol_data[timeframe]["time"].iloc[-1])

        age_minutes = (now - open_time).total_seconds() / 60

        # A healthy completed candle is 1 to 2 candle-lengths
        # old, measured from its open time.
        max_age = (
            2 * cfg.TIMEFRAME_MINUTES[timeframe]
            + cfg.DATA_GRACE_MINUTES
        )

        if age_minutes < -1:
            return _no_trade(
                symbol,
                "BAD_DATA",
                f"Latest {timeframe} candle is in the future."
            )

        if age_minutes > max_age:
            return _no_trade(
                symbol,
                "STALE_DATA",
                f"Latest {timeframe} candle is {age_minutes:.0f} "
                f"minutes old (limit {max_age:.0f})."
            )

    # --------------------------------------
    # STEP 4: Trading session
    # --------------------------------------

    if check_session and not _in_session(m15_close):
        return _no_trade(symbol, "OUTSIDE_SESSION")

    return None


# ==========================================
# THE ENTRY: PRICE, STOP, SIZE AND MARGIN
# ==========================================

def evaluate_entry(symbol, direction, symbol_data, broker, trend_info=None):
    """
    Steps 7 to 12: everything that happens AFTER a direction is
    chosen, whether by Strategy 1.0 or by a person.

    Checks the live price, builds the stop-loss and take-profit,
    applies the spread rule and the broker's minimum stop distance,
    sizes the position and checks the margin.

    Args:
        symbol: The broker's symbol name.
        direction: "BUY" or "SELL".
        symbol_data: Dict with processed "H4", "H1" and "M15" frames.
        broker: Object that provides live prices and account details.
        trend_info: Optional extra fields to attach to the result.

    Returns:
        The same kind of result as evaluate_trade.
    """

    if direction not in ("BUY", "SELL"):
        raise ValueError("Direction must be BUY or SELL.")

    trend_info = trend_info or {}
    m15_data = symbol_data["M15"]
    signal = direction

    # --------------------------------------
    # STEP 7: Live price and price sanity check
    # --------------------------------------

    tick = broker.tick(symbol)
    info = broker.symbol_info(symbol)

    if tick is None or info is None:
        return _no_trade(
            symbol,
            "DATA_UNAVAILABLE",
            "No live price or symbol information from the broker.",
            **trend_info
        )

    bid = tick.bid
    ask = tick.ask

    if (
        not _is_finite_number(bid)
        or not _is_finite_number(ask)
        or bid <= 0
        or ask < bid
    ):
        return _no_trade(
            symbol,
            "BAD_DATA",
            "Live bid and ask prices are invalid.",
            **trend_info
        )

    bid = float(bid)
    ask = float(ask)

    # The live price must be close to the last completed M15
    # candle. A price far outside that range usually means a bad
    # quote. Even when bid and ask agree with each other, both can
    # be wrong by the same amount, so the spread check alone
    # cannot catch it.
    last_close = float(m15_data.iloc[-1]["close"])
    atr_value = float(m15_data.iloc[-1]["atr_14"])

    if cfg.MAX_PRICE_JUMP_ATR > 0 and atr_value > 0:

        live_price = (bid + ask) / 2

        price_jump_atr = abs(live_price - last_close) / atr_value

        if price_jump_atr > cfg.MAX_PRICE_JUMP_ATR:
            return _no_trade(
                symbol,
                "PRICE_JUMP",
                f"Live price {live_price} is {price_jump_atr:.1f} ATR "
                f"from the last M15 close {last_close} "
                f"(limit {cfg.MAX_PRICE_JUMP_ATR}).",
                price_jump_atr=price_jump_atr,
                **trend_info
            )

    # --------------------------------------
    # STEP 8: Entry, stop-loss and take-profit
    # --------------------------------------

    # BUY trades enter at the ask price. SELL trades enter at the bid.
    entry_price = ask if signal == "BUY" else bid
    spread = ask - bid
    digits = int(info.digits)

    try:
        levels = calculate_stop_loss_take_profit(
            entry_price=entry_price,
            direction=signal,
            atr=atr_value,
            stop_multiplier=cfg.ATR_STOP_MULTIPLIER,
            risk_reward_ratio=cfg.RISK_REWARD_RATIO
        )
    except ValueError as error:
        return _no_trade(
            symbol,
            "BAD_DATA",
            f"Could not calculate trade levels: {error}",
            **trend_info
        )

    entry_price = round(entry_price, digits)

    stop_loss = _round_conservative(
        levels["stop_loss"], digits, signal
    )

    take_profit = _round_conservative(
        levels["take_profit"], digits, signal
    )

    stop_distance = abs(entry_price - stop_loss)
    reward_distance = abs(take_profit - entry_price)

    if stop_distance <= 0 or reward_distance <= 0:
        return _no_trade(
            symbol,
            "BAD_DATA",
            "Stop-loss or take-profit equals the entry price.",
            **trend_info
        )

    # --------------------------------------
    # STEP 9: Spread filter (10% of stop-loss)
    # --------------------------------------

    spread_to_stop = spread / stop_distance

    # The tiny extra amount absorbs floating-point noise
    # when the spread sits exactly on the limit.
    if spread_to_stop > cfg.MAX_SPREAD_TO_STOP + 1e-9:
        return _no_trade(
            symbol,
            "SPREAD_TOO_WIDE",
            f"Spread is {spread_to_stop:.1%} of the stop-loss "
            f"(limit {cfg.MAX_SPREAD_TO_STOP:.0%}).",
            spread_to_stop=spread_to_stop,
            **trend_info
        )

    # --------------------------------------
    # STEP 10: Broker minimum stop distance
    # --------------------------------------

    minimum_distance = float(info.trade_stops_level) * float(info.point)

    if stop_distance < minimum_distance or reward_distance < minimum_distance:
        return _no_trade(
            symbol,
            "STOP_TOO_CLOSE",
            f"Broker requires at least {minimum_distance} price distance.",
            **trend_info
        )

    # Real risk/reward after paying the spread.
    net_risk_reward = (
        (reward_distance - spread) / (stop_distance + spread)
    )

    plan = {
        "direction": signal,
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "stop_distance": stop_distance,
        "reward_distance": reward_distance,
        "planned_risk_reward": reward_distance / stop_distance,
        "net_risk_reward": net_risk_reward,
        "spread": spread,
        "spread_to_stop": spread_to_stop
    }

    # --------------------------------------
    # STEP 11: Position size within the risk limit
    # --------------------------------------

    try:
        sizing = broker.position_size(
            symbol,
            signal,
            entry_price,
            stop_loss,
            cfg.RISK_PERCENTAGE
        )

    except ValueError as error:

        text = str(error).lower()

        if "exceeds the permitted risk" in text:
            reason = "RISK_LIMIT"
        elif "minimum" in text or "below" in text:
            reason = "BELOW_MIN_VOLUME"
        else:
            reason = "SIZING_ERROR"

        return _no_trade(
            symbol, reason, str(error), plan=plan, **trend_info
        )

    except RuntimeError as error:
        return _no_trade(
            symbol,
            "DATA_UNAVAILABLE",
            f"Position sizing failed: {error}",
            plan=plan,
            **trend_info
        )

    volume = sizing["position_size"]

    # --------------------------------------
    # STEP 12: Free margin
    # --------------------------------------

    margin_needed = broker.margin_required(
        symbol, signal, volume, entry_price
    )

    free_margin = broker.free_margin()

    if margin_needed is None or free_margin is None:
        return _no_trade(
            symbol,
            "DATA_UNAVAILABLE",
            "Could not read margin information.",
            plan=plan,
            sizing=sizing,
            **trend_info
        )

    if margin_needed > free_margin * cfg.MAX_MARGIN_USAGE:
        return _no_trade(
            symbol,
            "INSUFFICIENT_MARGIN",
            f"Trade needs {margin_needed:.2f} margin; "
            f"free margin is {free_margin:.2f}.",
            plan=plan,
            sizing=sizing,
            **trend_info
        )

    # --------------------------------------
    # APPROVED
    # --------------------------------------

    return {
        "symbol": symbol,
        "decision": signal,
        "reasons": [],
        "message": "All checks passed. Waiting for your approval.",
        "plan": plan,
        "sizing": sizing,
        **trend_info
    }


# ==========================================
# MAIN EVALUATION
# ==========================================

def evaluate_trade(symbol, symbol_data, broker, now=None):
    """
    Evaluate one currency pair.

    Args:
        symbol: The broker's symbol name, e.g. "EURUSD".
        symbol_data: Dict with processed "H4", "H1" and "M15"
            DataFrames (output of the indicator pipeline).
        broker: Object that provides live prices and account
            information (see MT5Broker below).
        now: Current UTC time. Defaults to the real clock.
            Tests pass a fixed time here.

    Returns:
        dict with: symbol, decision (BUY, SELL or NO TRADE),
        reasons, message, plan and sizing.
    """

    if now is None:
        now = pd.Timestamp.now(tz="UTC")
    else:
        now = _as_utc(now)

    # Steps 1 to 4: data, timing and session.
    problem = check_data_and_timing(symbol, symbol_data, now)

    if problem:
        return problem

    h4_data = symbol_data["H4"]
    h1_data = symbol_data["H1"]
    m15_data = symbol_data["M15"]

    # --------------------------------------
    # STEP 5: Trend strength (optional)
    # --------------------------------------

    if cfg.MIN_TREND_GAP_ATR > 0:

        latest_h4 = h4_data.iloc[-1]

        gap = abs(
            float(latest_h4["ema_20"]) - float(latest_h4["ema_50"])
        )

        if gap < cfg.MIN_TREND_GAP_ATR * float(latest_h4["atr_14"]):
            return _no_trade(symbol, "TREND_TOO_WEAK")

    # --------------------------------------
    # STEP 6: Strategy 1.0 signal
    # --------------------------------------

    analysis = analyze_market(h4_data, h1_data, m15_data)

    h4_trend = analysis["h4_trend"]
    h1_trend = analysis["h1_trend"]
    signal = analysis["entry_signal"]

    trend_info = {"h4_trend": h4_trend, "h1_trend": h1_trend}

    if signal not in ("BUY", "SELL"):

        if h4_trend == "NEUTRAL":
            reason = "H4_NEUTRAL"
        elif h1_trend == "NEUTRAL":
            reason = "H1_NEUTRAL"
        elif h4_trend != h1_trend:
            reason = "HTF_DISAGREE"
        else:
            reason = "NO_ENTRY_PATTERN"

        return _no_trade(symbol, reason, **trend_info)

    # Steps 7 to 12: the entry.
    return evaluate_entry(
        symbol, signal, symbol_data, broker, trend_info
    )


# ==========================================
# EVALUATE THE WHOLE WATCHLIST
# ==========================================

def evaluate_watchlist(processed_data, broker, now=None):
    """
    Evaluate every pair in the processed market data.

    Returns:
        dict: {symbol: evaluation result}
    """

    results = {}

    for symbol, symbol_data in processed_data.items():

        results[symbol] = evaluate_trade(
            symbol, symbol_data, broker, now
        )

    return results


# ==========================================
# LIVE MT5 BROKER
# ==========================================

class MT5Broker:
    """
    Gives the evaluator live prices and account information
    from MetaTrader 5. Read-only: it never places orders.

    Use it as a context manager so MT5 is opened and closed once:

        with MT5Broker() as broker:
            result = evaluate_trade("EURUSD", data, broker)
    """

    def __init__(self, tick_attempts=3, retry_seconds=1.0):
        self.tick_attempts = tick_attempts
        self.retry_seconds = retry_seconds

    def __enter__(self):

        import MetaTrader5 as mt5

        if not mt5.initialize():
            raise RuntimeError(
                f"MT5 connection failed: {mt5.last_error()}"
            )

        return self

    def __exit__(self, exc_type, exc_value, traceback):

        import MetaTrader5 as mt5

        mt5.shutdown()

    def tick(self, symbol):
        """Latest bid and ask, retried briefly if MT5 hiccups."""

        import MetaTrader5 as mt5

        mt5.symbol_select(symbol, True)

        for attempt in range(self.tick_attempts):

            tick = mt5.symbol_info_tick(symbol)

            if tick is not None:
                return tick

            time_module.sleep(self.retry_seconds)

        return None

    def symbol_info(self, symbol):
        """Digits, point size and minimum stop distance."""

        import MetaTrader5 as mt5

        return mt5.symbol_info(symbol)

    def position_size(
        self, symbol, direction, entry_price, stop_loss, risk_percentage
    ):
        """Risk-based position size calculated through MT5."""

        from risk_management.mt5_position_sizing import (
            calculate_mt5_position_size
        )

        return calculate_mt5_position_size(
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            risk_percentage=risk_percentage
        )

    def margin_required(self, symbol, direction, volume, price):
        """Margin MT5 needs to open this position, or None."""

        import MetaTrader5 as mt5

        order_type = (
            mt5.ORDER_TYPE_BUY
            if direction == "BUY"
            else mt5.ORDER_TYPE_SELL
        )

        return mt5.order_calc_margin(
            order_type, symbol, float(volume), float(price)
        )

    def free_margin(self):
        """Free margin on the account, or None."""

        import MetaTrader5 as mt5

        account = mt5.account_info()

        if account is None:
            return None

        return account.margin_free

    # --------------------------------------
    # Account state, for the trade check
    # --------------------------------------

    def account_balance(self):
        """Account balance, or None."""

        import MetaTrader5 as mt5

        account = mt5.account_info()

        if account is None:
            return None

        return account.balance

    def open_positions(self):
        """
        Trades that are open right now, with the money each risks.

        Each item is {"symbol", "direction", "risk_money",
        "assumed_risk"}. Risk is the loss if the stop-loss is hit,
        measured from the price the trade opened at. A trade with no
        stop-loss has no known risk, so the normal risk per trade is
        assumed and assumed_risk is True.
        """

        import MetaTrader5 as mt5

        from risk_management.account_state import assumed_position_risk

        positions = mt5.positions_get()

        if positions is None:
            raise RuntimeError(
                f"Could not read open positions: {mt5.last_error()}"
            )

        balance = self.account_balance()

        result = []

        for position in positions:

            is_buy = position.type == mt5.POSITION_TYPE_BUY

            direction = "BUY" if is_buy else "SELL"

            if position.sl and position.sl > 0:

                order_type = (
                    mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL
                )

                profit = mt5.order_calc_profit(
                    order_type,
                    position.symbol,
                    position.volume,
                    position.price_open,
                    position.sl
                )

                if profit is None:
                    raise RuntimeError(
                        f"Could not calculate the risk of "
                        f"{position.symbol}: {mt5.last_error()}"
                    )

                # A stop-loss past the entry in the profitable
                # direction locks in a gain, so nothing is at risk.
                risk = abs(profit) if profit < 0 else 0.0

                assumed = False

            else:

                if balance is None:
                    raise RuntimeError("Could not read the balance.")

                risk = assumed_position_risk(balance)

                assumed = True

            result.append({
                "symbol": position.symbol,
                "direction": direction,
                "risk_money": float(risk),
                "assumed_risk": assumed
            })

        return result

    def daily_loss(self, now=None):
        """
        Money lost so far in the current forex day, as a positive
        number (0 if the day is break-even or ahead).

        Counts closed trades since 17:00 New York time and the
        current profit or loss on open trades.
        """

        from datetime import timedelta

        import MetaTrader5 as mt5

        from data.market_data import convert_broker_timestamps_to_utc
        from risk_management.account_state import (
            daily_loss_from,
            forex_day_start,
            realized_result_since
        )

        moment = (
            pd.Timestamp.now(tz="UTC") if now is None else _as_utc(now)
        )

        day_start = forex_day_start(moment)

        # Ask for a generous window, then keep only deals after the
        # day began. This avoids depending on how MT5 reads the dates.
        deals = mt5.history_deals_get(
            (day_start - timedelta(hours=12)).to_pydatetime(),
            (moment + timedelta(hours=12)).to_pydatetime()
        )

        if deals is None:
            raise RuntimeError(
                f"Could not read today's deals: {mt5.last_error()}"
            )

        positions = mt5.positions_get()

        if positions is None:
            raise RuntimeError(
                f"Could not read open positions: {mt5.last_error()}"
            )

        realized = realized_result_since(
            deals, day_start, convert_broker_timestamps_to_utc
        )

        floating = sum(
            position.profit + position.swap for position in positions
        )

        return daily_loss_from(realized, floating)
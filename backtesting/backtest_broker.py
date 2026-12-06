# ==========================================
# FOREXAI: BACKTEST BROKER
# ==========================================

# Stands in for MetaTrader 5 during a backtest.
#
# It gives the evaluator the same things the live broker does:
# a price, symbol details and a position size. The numbers come
# from the historical candle being replayed and from the symbol
# specifications saved by the download script.
#
# Nothing here talks to MT5.

import math
from types import SimpleNamespace


class BacktestBroker:
    """
    Broker used by the backtester.

    Call set_bar() with the candle being replayed, then pass this
    object to evaluate_trade() exactly like the live MT5Broker.
    """

    def __init__(self, specs, balance):
        self.specs = specs
        self.balance = balance
        self._close = None
        self._spread_points = 0

    # --------------------------------------
    # The candle currently being replayed
    # --------------------------------------

    def set_bar(self, close, spread_points):
        """
        Set the latest completed candle.

        MT5 candle prices are BID prices. The ask price is the
        bid plus the recorded spread.
        """

        self._close = float(close)
        self._spread_points = float(spread_points)

    # --------------------------------------
    # Same methods as MT5Broker
    # --------------------------------------

    def tick(self, symbol):
        """Bid and ask built from the current candle."""

        point = self.specs[symbol]["point"]

        spread = self._spread_points * point

        return SimpleNamespace(
            bid=self._close,
            ask=self._close + spread
        )

    def symbol_info(self, symbol):
        """Price precision and the broker's minimum stop distance."""

        spec = self.specs[symbol]

        return SimpleNamespace(
            digits=spec["digits"],
            point=spec["point"],
            trade_stops_level=spec["trade_stops_level"]
        )

    def position_size(
        self, symbol, direction, entry_price, stop_loss, risk_percentage
    ):
        """
        Lot size that risks the chosen percentage of the balance.

        The lot size is rounded DOWN to the broker's lot step, so
        the loss at the stop-loss never goes above the risk amount.
        """

        spec = self.specs[symbol]

        risk_amount = self.balance * risk_percentage / 100

        stop_distance = abs(entry_price - stop_loss)

        tick_value = (
            spec.get("trade_tick_value_loss")
            or spec["trade_tick_value"]
        )

        # Money lost per lot if the stop-loss is hit.
        loss_per_lot = (
            stop_distance / spec["trade_tick_size"]
        ) * tick_value

        if loss_per_lot <= 0:
            raise ValueError("Loss per lot must be greater than zero.")

        step = spec["volume_step"]

        raw_volume = risk_amount / loss_per_lot

        # The tiny extra amount absorbs floating-point noise.
        volume = math.floor(raw_volume / step + 1e-9) * step
        volume = round(volume, 8)

        if volume < spec["volume_min"]:
            raise ValueError(
                "Position size is below the broker minimum volume."
            )

        volume = min(volume, spec["volume_max"])

        return {
            "position_size": volume,
            "risk_amount": risk_amount,
            "projected_trade_loss": loss_per_lot * volume
        }

    def margin_required(self, symbol, direction, volume, price):
        """Margin is not modelled in the backtest."""

        return 0.0

    def free_margin(self):
        """Margin is not modelled in the backtest."""

        return float("inf")
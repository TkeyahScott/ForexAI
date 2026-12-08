# ==========================================
# FOREXAI: ACCOUNT RISK LIMITS
# ==========================================

# Limits that protect the whole account, not just one trade.
# Per-trade settings (risk per trade, ATR stop, spread limit) stay
# in strategy_config.py.
#
# These numbers are choices about how much risk you are
# comfortable with. They are starting points. Change them here.


# The most trades open at the same time.
MAX_OPEN_TRADES = 3

# The most trades that may lean the same way on one currency.
# BUY EURUSD is long EUR and short USD. SELL USDCHF is short USD
# and long CHF. With a limit of 2, a third trade that is short USD
# is refused, because several trades are really one bet.
MAX_TRADES_PER_CURRENCY_SIDE = 2

# The most money at risk across all open trades and the new one,
# as a percentage of the account balance. With 1% per trade, 3%
# allows three full-risk trades.
MAX_TOTAL_RISK_PERCENT = 3.0

# Stop opening trades once today's loss, plus the risk of the new
# trade, would go beyond this percentage of the account balance.
MAX_DAILY_LOSS_PERCENT = 3.0